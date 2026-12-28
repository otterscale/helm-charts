#!/bin/bash
# Brings an existing Keycloak realm to the settings in the plan, which
# templates/keycloak-setup-job.yaml takes from files/keycloak-realm.json:
# --import-realm seeds only a realm that does not exist yet, so a realm from an
# earlier chart never gets them otherwise. Checks each setting first and
# changes only what differs, so a run against a realm that has them changes
# nothing. Runs in Keycloak's own image, for kcadm.sh.
#
# Logs in as a client of the realm made for this Job (KEYCLOAK_SETUP_CLIENT).
# When that client cannot log in or lacks a role it needs, as on the first
# upgrade from a chart without it, logs in as Keycloak's admin once to make or
# repair it, then goes on as the client. When neither can log in, prints the
# steps to make the client by hand.
#
# Environment: KEYCLOAK_URL, KEYCLOAK_REALM, KEYCLOAK_SETUP_CLIENT,
# KEYCLOAK_SETUP_CLIENT_FILE (its settings), KEYCLOAK_SETUP_CLIENT_ROLES (its
# roles of KEYCLOAK_REALM_MANAGEMENT), KEYCLOAK_ADMIN_API_SCOPE,
# KC_CLI_CLIENT_SECRET (its secret, which kcadm.sh reads by itself),
# KEYCLOAK_ADMIN_USER, KC_CLI_PASSWORD (the admin password, which kcadm.sh
# reads by itself), KEYCLOAK_WAIT_SECONDS, KEYCLOAK_SETUP_PLAN,
# KEYCLOAK_SETUP_MANUAL_STEPS (the steps to print); named in messages only:
# KEYCLOAK_SETUP_CLIENT_SECRET_NAME, KEYCLOAK_ADMIN_SECRET,
# KEYCLOAK_SETUP_LOG_COMMAND, KEYCLOAK_SETUP_MANUAL_STEPS_SOURCE,
# KEYCLOAK_SETUP_RELEASE, KEYCLOAK_SETUP_NAMESPACE, KEYCLOAK_SETUP_KEYCLOAK,
# KEYCLOAK_CONSOLE_URL.
#
# The plan has one setting per line, tab-separated:
#   mapper <clientId> <name> <protocol> <protocolMapper> <key=value>...
#   group-role <group> <clientId> <role>
#   admin-api-scope <clientId>
#   service-account-roles <clientId> <clientId of the roles> <role>...
#   admin-permissions
#   policy <type> <name> <key=value>...
#   permission <type> <name> <key=value>...
#   no-mapper <clientId> <name> <protocolMapper>
# policy and permission need admin-permissions before them, and
# service-account-roles goes before it: see ensure_service_account_roles. See
# ensure_authz for their keys.
set -uo pipefail

KCADM=/opt/keycloak/bin/kcadm.sh
KCADM_CONFIG=/tmp/kcadm.config
ADMIN_KCADM_CONFIG=/tmp/kcadm-admin.config
ERROR_FILE=/tmp/keycloak-setup.error
# Present when Keycloak answered, and turned down both the client and the
# admin.
NO_LOGIN_FILE=/tmp/keycloak-setup.no-login
ATTEMPTS=3
RETRY_SECONDS=10
HTTP_TIMEOUT_SECONDS=10
REALM_MANAGEMENT=$KEYCLOAK_REALM_MANAGEMENT
FIX_HINT="Helm shows only that the job failed; this log has the reason: $KEYCLOAK_SETUP_LOG_COMMAND. Fix the cause and upgrade again, or set it by hand and turn this job off with keycloakSetup.enabled=false: see \"Keycloak setup job\" in the README.md of the otterscale chart."

log() { printf 'keycloak-setup: %s\n' "$*"; }

# fail STEP REASON: records why the run stopped and ends it.
fail() {
	printf 'step "%s" failed: %s\n' "$1" "$2" >"$ERROR_FILE"
	exit 1
}

# must STEP COMMAND...: prints COMMAND's output. When COMMAND fails, ends the
# run with STEP, and COMMAND's output as the reason.
must() {
	local step=$1 out
	shift
	out=$("$@" 2>&1) || fail "$step" "$out"
	printf '%s' "$out"
}

# Not from stdin, which is the plan inside configure's loop.
kcadm() { "$KCADM" "$@" --config "$KCADM_CONFIG" </dev/null; }
realm_kcadm() { kcadm "$@" -r "$KEYCLOAK_REALM"; }
# As the admin, only to make or repair the client. stdin is passed on, for
# the client secret, which must not be an argument. Without the client's
# secret in the environment: kcadm.sh 26.8.2 reads KC_CLI_CLIENT_SECRET only
# for a client login (BaseConfigCredentialsCmd), but the admin's calls have no
# use for it either way.
admin_kcadm_bare() { env -u KC_CLI_CLIENT_SECRET "$KCADM" "$@" --config "$ADMIN_KCADM_CONFIG"; }
# shellcheck disable=SC2317 # called through must and id_of
admin_kcadm() { admin_kcadm_bare "$@" -r "$KEYCLOAK_REALM"; }

# http_status URL: the HTTP status of GET URL, by bash's /dev/tcp, since the
# image has no curl. Empty when nothing answers within HTTP_TIMEOUT_SECONDS.
http_status() {
	local rest=${1#http://} hostport path host port
	hostport=${rest%%/*}
	path=/${rest#*/}
	host=${hostport%:*}
	port=${hostport##*:}
	[[ $port == "$hostport" ]] && port=80
	# shellcheck disable=SC2016 # expanded by the inner bash
	timeout "$HTTP_TIMEOUT_SECONDS" bash -c '
		exec 3<>"/dev/tcp/$0/$1" || exit 1
		printf "GET %s HTTP/1.0\r\nHost: %s\r\nConnection: close\r\n\r\n" "$2" "$0" >&3
		read -r _ status _ <&3 && printf "%s" "$status"' "$host" "$port" "$path" 2>/dev/null
}

# wait_for_keycloak DEADLINE: until Keycloak serves its master realm, at most
# until SECONDS reaches DEADLINE.
wait_for_keycloak() {
	log "waiting for Keycloak at $KEYCLOAK_URL"
	until [[ $(http_status "$KEYCLOAK_URL/realms/master") == 200 ]]; do
		if ((SECONDS >= $1)); then
			fail "wait for Keycloak" "no answer from $KEYCLOAK_URL within ${KEYCLOAK_WAIT_SECONDS}s (keycloakSetup.waitSeconds)"
		fi
		sleep 5
	done
}

# id_of KCADM_FN CLIENT_ID: Keycloak's id of the client, empty when the realm
# has none. Fails when Keycloak refuses to tell.
id_of() {
	"$1" get clients -q "clientId=$2" --fields id --format csv --noquotes
}

# cannot_tell OUTPUT: why the client's roles are unknown, from the OUTPUT of
# the read that failed.
cannot_tell() {
	printf 'it cannot tell whether it holds %s of %s (%s)' \
		"$KEYCLOAK_SETUP_CLIENT_ROLES" "$REALM_MANAGEMENT" "${1##*$'\n'}"
}

# client_ready: logs in as the client and checks that it holds every role the
# run needs. When not, prints why and returns 1.
client_ready() {
	local out cid user rm have role missing=()
	out=$(kcadm config credentials --server "$KEYCLOAK_URL" --realm "$KEYCLOAK_REALM" \
		--client "$KEYCLOAK_SETUP_CLIENT" 2>&1) || {
		printf 'it cannot log in: %s' "${out##*$'\n'}"
		return 1
	}
	# Without the admin API scope, Keycloak answers 401 to any request, and
	# without manage-clients 403 to this one.
	cid=$(id_of realm_kcadm "$KEYCLOAK_SETUP_CLIENT" 2>&1) || {
		printf 'the Admin API refuses it (%s); it needs client scope %s, and roles %s of %s' \
			"${cid##*$'\n'}" "$KEYCLOAK_ADMIN_API_SCOPE" "$KEYCLOAK_SETUP_CLIENT_ROLES" "$REALM_MANAGEMENT"
		return 1
	}
	user=$(realm_kcadm get "clients/$cid/service-account-user" --fields id --format csv --noquotes 2>&1) ||
		{ cannot_tell "$user"; return 1; }
	rm=$(id_of realm_kcadm "$REALM_MANAGEMENT" 2>&1) || { cannot_tell "$rm"; return 1; }
	have=$(realm_kcadm get "users/$user/role-mappings/clients/$rm/composite" \
		--fields name --format csv --noquotes 2>&1) || { cannot_tell "$have"; return 1; }
	for role in $KEYCLOAK_SETUP_CLIENT_ROLES; do
		grep -qxF "$role" <<<"$have" || missing+=("$role")
	done
	if ((${#missing[@]})); then
		printf 'it lacks %s of %s' "${missing[*]}" "$REALM_MANAGEMENT"
		return 1
	fi
}

# json_string VALUE: VALUE as a JSON string.
json_string() {
	local s=${1//\\/\\\\}
	printf '"%s"' "${s//\"/\\\"}"
}

# add_admin_api_scope KCADM_FN CLIENT_ID CLIENT_UUID: the client has the Admin
# API's client scope among its default ones, by KCADM_FN (admin_kcadm or
# realm_kcadm). Keycloak does not make a scope default while the client has it
# as optional: it answers success and changes nothing. As optional the scope
# reaches no token that does not ask for it, so it is moved, which takes
# nothing away. Reads the default scopes again after, to fail rather than log
# a change that did not happen.
add_admin_api_scope() {
	local kcadm=$1 client=$2 cid=$3 scope=$KEYCLOAK_ADMIN_API_SCOPE scopes optional scope_id
	scopes=$(must "read the default client scopes of client $client" "$kcadm" get \
		"clients/$cid/default-client-scopes" --fields name --format csv --noquotes </dev/null) || exit 1
	if grep -qxF "$scope" <<<"$scopes"; then
		log "client $client: already has default client scope $scope"
		return
	fi
	scope_id=$(must "find client scope $scope" "$kcadm" get client-scopes \
		--fields id,name --format csv --noquotes </dev/null) || exit 1
	scope_id=$(grep ",$scope\$" <<<"$scope_id")
	[[ -n $scope_id ]] || fail "find client scope $scope" \
		"realm $KEYCLOAK_REALM has none; Keycloak 26.8.2 and later make it in every realm"
	scope_id=${scope_id%%,*}
	optional=$(must "read the optional client scopes of client $client" "$kcadm" get \
		"clients/$cid/optional-client-scopes" --fields name --format csv --noquotes </dev/null) || exit 1
	if grep -qxF "$scope" <<<"$optional"; then
		must "remove optional client scope $scope from client $client" "$kcadm" delete \
			"clients/$cid/optional-client-scopes/$scope_id" </dev/null >/dev/null || exit 1
		log "client $client: removed $scope from its optional client scopes, where it reaches a token only when the request asks for it, to make it a default one"
	fi
	must "add client scope $scope to client $client" "$kcadm" update \
		"clients/$cid/default-client-scopes/$scope_id" </dev/null >/dev/null || exit 1
	scopes=$(must "read the default client scopes of client $client" "$kcadm" get \
		"clients/$cid/default-client-scopes" --fields name --format csv --noquotes </dev/null) || exit 1
	grep -qxF "$scope" <<<"$scopes" || fail "add client scope $scope to client $client" \
		"Keycloak answered success, but the client still lacks it among its default client scopes"
	log "client $client: added default client scope $scope"
}

# repair_client: as the admin, makes the client, or brings an existing one to
# its settings: the secret in its Secret, its scopes and roles.
repair_client() {
	local client=$KEYCLOAK_SETUP_CLIENT cid user role roles=()
	must "find realm $KEYCLOAK_REALM" admin_kcadm_bare get "realms/$KEYCLOAK_REALM" --fields realm \
		</dev/null >/dev/null || exit 1
	cid=$(must "find client $client" id_of admin_kcadm "$client") || exit 1
	if [[ -z $cid ]]; then
		log "client $client does not exist yet, as before the first upgrade with it; making it"
		cid=$(must "add client $client" admin_kcadm create clients -f "$KEYCLOAK_SETUP_CLIENT_FILE" -i </dev/null) || exit 1
		log "added client $client"
	else
		must "update client $client" admin_kcadm update "clients/$cid" --merge -f "$KEYCLOAK_SETUP_CLIENT_FILE" \
			</dev/null >/dev/null || exit 1
		log "client $client: brought to its settings"
	fi
	# printf is a builtin: the secret reaches kcadm.sh on stdin only.
	printf '{"secret":%s}' "$(json_string "$KC_CLI_CLIENT_SECRET")" |
		must "set the secret of client $client" admin_kcadm update "clients/$cid" --merge -f - >/dev/null || exit 1
	log "client $client: secret set to the one in Secret $KEYCLOAK_SETUP_CLIENT_SECRET_NAME"

	add_admin_api_scope admin_kcadm "$client" "$cid"

	user=$(must "find the service account of client $client" admin_kcadm get \
		"clients/$cid/service-account-user" --fields id --format csv --noquotes </dev/null) || exit 1
	for role in $KEYCLOAK_SETUP_CLIENT_ROLES; do
		roles+=(--rolename "$role")
	done
	must "give client $client roles of $REALM_MANAGEMENT" admin_kcadm add-roles --uid "$user" \
		--cclientid "$REALM_MANAGEMENT" "${roles[@]}" </dev/null >/dev/null || exit 1
	log "client $client: holds $KEYCLOAK_SETUP_CLIENT_ROLES of $REALM_MANAGEMENT"
}

# login: as the client, after making or repairing it as the admin if need be.
login() {
	local why admin
	if why=$(client_ready); then
		log "logged in as client $KEYCLOAK_SETUP_CLIENT"
		return
	fi
	log "client $KEYCLOAK_SETUP_CLIENT is not ready ($why); logging in as $KEYCLOAK_ADMIN_USER of the master realm to check it"
	if ! admin=$(admin_kcadm_bare config credentials --server "$KEYCLOAK_URL" --realm master \
		--user "$KEYCLOAK_ADMIN_USER" </dev/null 2>&1); then
		# Only a Keycloak that answers can have turned the two down: one that
		# stopped answering, as while an upgrade replaces its pod, is retried.
		if [[ $(http_status "$KEYCLOAK_URL/realms/master") != 200 ]]; then
			fail "log in to Keycloak" "Keycloak stopped answering at $KEYCLOAK_URL (${admin##*$'\n'})"
		fi
		: >"$NO_LOGIN_FILE"
		fail "log in to Keycloak" "neither client $KEYCLOAK_SETUP_CLIENT ($why; secret from Secret $KEYCLOAK_SETUP_CLIENT_SECRET_NAME) nor $KEYCLOAK_ADMIN_USER of the master realm (${admin##*$'\n'}; password from Secret $KEYCLOAK_ADMIN_SECRET) can log in"
	fi
	repair_client
	rm -f "$ADMIN_KCADM_CONFIG"
	why=$(client_ready) || fail "log in as client $KEYCLOAK_SETUP_CLIENT" "still, after the repair: $why"
	log "logged in as client $KEYCLOAK_SETUP_CLIENT"
}

# client_uuid CLIENT_ID: Keycloak's id of the client.
client_uuid() {
	local uuid
	uuid=$(must "find client $1" id_of realm_kcadm "$1") || exit 1
	[[ -n $uuid ]] || fail "find client $1" "realm $KEYCLOAK_REALM has no client $1"
	printf '%s' "$uuid"
}

# client_role CLIENT_ID ROLE: Keycloak's id of the client's role.
client_role() {
	local cid
	cid=$(client_uuid "$1") || exit 1
	must "find role $2 of client $1" realm_kcadm get "clients/$cid/roles/$2" --fields id --format csv --noquotes
}

# ensure_mapper CLIENT_ID NAME PROTOCOL PROTOCOL_MAPPER KEY=VALUE...
# Only the keys given are compared and set: Keycloak adds keys of its own to a
# mapper's config, and an admin may have added others. Keycloak 26.8.2, for
# one, writes multivalued into a group membership mapper on every token it
# issues (GroupMembershipMapper.setClaim: "force multivalued as the attribute
# is not defined for this mapper").
ensure_mapper() {
	local client=$1 name=$2 protocol=$3 type=$4
	shift 4
	local cid kv mappers row line='' want got mapper_id keys=() values=() sets=()
	cid=$(client_uuid "$client") || exit 1
	for kv in "$@"; do
		keys+=("${kv%%=*}")
		values+=("${kv#*=}")
		sets+=(-s "config.\"${kv%%=*}\"=${kv#*=}")
	done
	# One CSV row per mapper: "id","name","protocolMapper", then the values of
	# the keys asked for, quoted, or empty where the mapper has no such key.
	mappers=$(must "read the mappers of client $client" realm_kcadm get "clients/$cid/protocol-mappers/models" \
		--format csv --fields "id,name,protocolMapper,config($(IFS=,; printf '%s' "${keys[*]}"))") || exit 1
	while IFS= read -r row; do
		[[ ${row#*,} == "\"$name\","* ]] && line=$row
	done <<<"$mappers"
	want=$(printf '"%s",' "$name" "$type" "${values[@]}")
	want=${want%,}

	if [[ -z $line ]]; then
		must "add mapper $name to client $client" realm_kcadm create "clients/$cid/protocol-mappers/models" \
			-s "name=$name" -s "protocol=$protocol" -s "protocolMapper=$type" "${sets[@]}" >/dev/null || exit 1
		log "client $client: added mapper $name"
		return
	fi
	got=${line#*,}
	if [[ $got == "$want" ]]; then
		log "client $client: mapper $name is already set"
		return
	fi
	if [[ $got != "\"$name\",\"$type\","* ]]; then
		fail "update mapper $name of client $client" "it is not a $type mapper; rename or remove it"
	fi
	mapper_id=${line%%,*}
	must "update mapper $name of client $client" realm_kcadm update \
		"clients/$cid/protocol-mappers/models/${mapper_id//\"/}" "${sets[@]}" >/dev/null || exit 1
	log "client $client: updated mapper $name"
}

# ensure_no_mapper CLIENT_ID NAME PROTOCOL_MAPPER: the client has no mapper of
# that name and type. One of that name and another type is not the chart's, and
# stays.
ensure_no_mapper() {
	local client=$1 name=$2 type=$3 cid mappers row mapper_id=''
	cid=$(client_uuid "$client") || exit 1
	mappers=$(must "read the mappers of client $client" realm_kcadm get "clients/$cid/protocol-mappers/models" \
		--fields id,name,protocolMapper --format csv --noquotes) || exit 1
	while IFS= read -r row; do
		[[ ${row#*,} == "$name,$type" ]] && mapper_id=${row%%,*}
	done <<<"$mappers"
	if [[ -z $mapper_id ]]; then
		log "client $client: already has no mapper $name"
		return
	fi
	must "remove mapper $name from client $client" realm_kcadm delete \
		"clients/$cid/protocol-mappers/models/$mapper_id" >/dev/null || exit 1
	log "client $client: removed mapper $name"
}

# ensure_group_role GROUP CLIENT_ID ROLE: the top-level group exists and holds
# the client role, which exists.
ensure_group_role() {
	local group=$1 client=$2 role=$3 cid roles groups id path gid=''
	cid=$(client_uuid "$client") || exit 1
	roles=$(must "read the roles of client $client" realm_kcadm get "clients/$cid/roles" \
		--fields name --format csv --noquotes) || exit 1
	if ! grep -qxF "$role" <<<"$roles"; then
		must "add role $role to client $client" realm_kcadm create "clients/$cid/roles" -s "name=$role" >/dev/null || exit 1
		log "client $client: added role $role"
	fi

	groups=$(must "find group /$group" realm_kcadm get groups -q exact=true -q "search=$group" \
		--fields id,path --format csv --noquotes) || exit 1
	while IFS=, read -r id path; do
		[[ $path == "/$group" ]] && gid=$id
	done <<<"$groups"
	if [[ -z $gid ]]; then
		gid=$(must "add group /$group" realm_kcadm create groups -s "name=$group" -i) || exit 1
		log "added group /$group"
	fi

	roles=$(must "read the roles of group /$group" realm_kcadm get "groups/$gid/role-mappings/clients/$cid" \
		--fields name --format csv --noquotes) || exit 1
	if grep -qxF "$role" <<<"$roles"; then
		log "group /$group: already holds role $role of client $client"
		return
	fi
	must "give group /$group role $role of client $client" realm_kcadm add-roles \
		--gid "$gid" --cclientid "$client" --rolename "$role" >/dev/null || exit 1
	log "group /$group: given role $role of client $client"
}

# ensure_admin_api_scope CLIENT_ID: the client has the Admin API's client scope
# among its default ones. Keycloak 26.8.2 makes it in every realm on its
# upgrade, but gives it only to its own admin clients: a client that calls the
# Admin API, such as the dashboard's, gets 401 until it has it.
ensure_admin_api_scope() {
	local cid
	cid=$(client_uuid "$1") || exit 1
	add_admin_api_scope realm_kcadm "$1" "$cid"
}

# service_account CLIENT_ID: Keycloak's id of the user of the client's service
# account.
service_account() {
	local cid
	cid=$(client_uuid "$1") || exit 1
	must "find the service account of client $1" realm_kcadm get "clients/$cid/service-account-user" \
		--fields id --format csv --noquotes
}

# ensure_service_account_roles CLIENT_ID FROM ROLE...: the client's service
# account has the roles of client FROM. Once admin permissions are on, Keycloak
# 26.8.2 lets only an admin of the master realm give a role of
# realm-management (403 for any other), so the plan has this before them.
ensure_service_account_roles() {
	local client=$1 from=$2 user from_cid have role out
	shift 2
	user=$(service_account "$client") || exit 1
	from_cid=$(client_uuid "$from") || exit 1
	have=$(must "read the roles of the service account of client $client" realm_kcadm get \
		"users/$user/role-mappings/clients/$from_cid/composite" --fields name --format csv --noquotes) || exit 1
	for role in "$@"; do
		if grep -qxF "$role" <<<"$have"; then
			log "client $client: its service account already has role $role of $from"
			continue
		fi
		out=$(realm_kcadm add-roles --uid "$user" --cclientid "$from" --rolename "$role" 2>&1) ||
			fail "give the service account of client $client role $role of $from" \
				"$out. Where the realm's Admin Permissions are on already, only an admin of the master realm can: Clients > $client > Service account roles > Assign role"
		log "client $client: gave its service account role $role of $from"
	done
}

# ensure_admin_permissions: Keycloak's fine-grained admin permissions are on
# for the realm. Sets AUTHZ, where the policies and permissions are. Sends that
# one setting only: a merge would send back the whole realm.
ensure_admin_permissions() {
	local on cid
	on=$(must "read whether admin permissions are on" kcadm get "realms/$KEYCLOAK_REALM" \
		--fields adminPermissionsEnabled --format csv --noquotes) || exit 1
	if [[ $on == true ]]; then
		log "admin permissions are already on"
	else
		must "turn on admin permissions" kcadm update "realms/$KEYCLOAK_REALM" --no-merge \
			-s adminPermissionsEnabled=true >/dev/null || exit 1
		log "turned on admin permissions"
	fi
	cid=$(client_uuid admin-permissions) || exit 1
	AUTHZ=clients/$cid/authz/resource-server
}

# sorted_list: the lines of stdin, sorted and joined by commas.
sorted_list() { sort | paste -sd, -; }

# ensure_authz KIND TYPE NAME KEY=VALUE...: the admin permissions have the
# policy or permission (KIND) NAME with these settings and no others. The keys
# are those of Keycloak's API, with names in place of its ids:
#   roles=<clientId>/<role>   whoever holds the role, also through a group
#   users=<clientId>          that client's service account
#   policies=<name>,...       the policies it combines
#   decisionStrategy=...      how; UNANIMOUS (all of them) when left out
#   resourceType=<type>       what a permission is for
#   resources=<clientId>      the one client, or <type> for all of that type
#   scopes=<scope>,...        what it lets do
ensure_authz() {
	local kind=$1 type=$2 name=$3 strategy=UNANIMOUS settings='' links=() kv value resource_type=''
	local link rows row id='' want got body names
	shift 3
	for kv in "$@"; do
		value=${kv#*=}
		case ${kv%%=*} in
		roles)
			value=$(client_role "${value%/*}" "${value##*/}") || exit 1
			settings+=",\"roles\":[{\"id\":\"$value\",\"required\":false}],\"fetchRoles\":true"
			;;
		users)
			value=$(service_account "$value") || exit 1
			settings+=",\"users\":[\"$value\"]"
			;;
		decisionStrategy) strategy=$value ;;
		resourceType)
			resource_type=$value
			settings+=",\"resourceType\":\"$value\""
			;;
		resources)
			[[ $value == "$resource_type" ]] || value=$(client_uuid "$value") || exit 1
			links+=("resources=$value")
			;;
		policies | scopes) links+=("${kv%%=*}=$(tr , '\n' <<<"$value" | sorted_list)") ;;
		*) fail "read the plan" "unknown setting ${kv%%=*} of $kind $name" ;;
		esac
	done
	want="{\"logic\":\"POSITIVE\",\"decisionStrategy\":\"$strategy\"$settings}"
	body="{\"name\":\"$name\",${want#\{}"
	for link in "${links[@]}"; do
		want+=$'\n'$link
		value=${link#*=}
		body="${body%\}},\"${link%%=*}\":[\"${value//,/\",\"}\"]}"
	done

	# name= also finds longer names, and Keycloak returns 100 without max.
	rows=$(must "find $kind $name" realm_kcadm get "$AUTHZ/$kind" -q "name=$name" -q max=1000 \
		--fields id,name,type --format csv --noquotes) || exit 1
	while IFS= read -r row; do
		[[ ${row#*,} == "$name,$type" ]] && id=${row%%,*}
	done <<<"$rows"
	if [[ -z $id ]]; then
		must "add $kind $name" realm_kcadm create "$AUTHZ/$kind/$type" -b "$body" >/dev/null || exit 1
		log "admin permissions: added $kind $name"
		return
	fi

	got=$(must "read $kind $name" realm_kcadm get "$AUTHZ/$kind/$type/$id" \
		--fields 'logic,decisionStrategy,resourceType,roles(id,required),fetchRoles,users') || exit 1
	got=${got//[[:space:]]/}
	for link in "${links[@]%%=*}"; do
		names=$(must "read the $link of $kind $name" realm_kcadm get \
			"$AUTHZ/policy/$id/${link/#policies/associatedPolicies}" --fields name --format csv --noquotes) || exit 1
		got+=$'\n'$link=$(sorted_list <<<"$names")
	done
	if [[ $got == "$want" ]]; then
		log "admin permissions: $kind $name is already set"
		return
	fi
	must "update $kind $name" realm_kcadm update "$AUTHZ/$kind/$type/$id" --no-merge -b "$body" >/dev/null || exit 1
	log "admin permissions: updated $kind $name"
}

# configure DEADLINE: one run through the plan.
configure() {
	local fields
	wait_for_keycloak "$1"
	login
	while IFS=$'\t' read -r -a fields; do
		case ${fields[0]-} in
		mapper) ensure_mapper "${fields[@]:1}" ;;
		no-mapper) ensure_no_mapper "${fields[@]:1}" ;;
		group-role) ensure_group_role "${fields[@]:1}" ;;
		admin-api-scope) ensure_admin_api_scope "${fields[@]:1}" ;;
		service-account-roles) ensure_service_account_roles "${fields[@]:1}" ;;
		admin-permissions) ensure_admin_permissions ;;
		policy | permission) ensure_authz "${fields[@]}" ;;
		'') ;;
		*) fail "read the plan" "unknown setting ${fields[0]}" ;;
		esac
	done <"$KEYCLOAK_SETUP_PLAN"
}

# Keycloak can stop answering mid-run while an upgrade replaces its pod, so a
# failed run is tried again, waiting for Keycloak again until the same deadline.
# The reason comes last: the pod's termination message is the log's last lines.
main() {
	local deadline=$((SECONDS + KEYCLOAK_WAIT_SECONDS)) attempt
	# The admin's token goes, however the run ends.
	trap 'rm -f "$ADMIN_KCADM_CONFIG"' EXIT
	for ((attempt = 1; attempt <= ATTEMPTS; attempt++)); do
		rm -f "$ERROR_FILE" "$NO_LOGIN_FILE"
		if (configure "$deadline"); then
			log "done: realm $KEYCLOAK_REALM has every setting"
			exit 0
		fi
		[[ -s $ERROR_FILE ]] || printf 'stopped by an unexpected error, see the lines above\n' >"$ERROR_FILE"
		((attempt < ATTEMPTS && SECONDS < deadline)) || break
		log "attempt $attempt of $ATTEMPTS: $(<"$ERROR_FILE")"
		sleep "$RETRY_SECONDS"
	done
	if [[ -e $NO_LOGIN_FILE ]]; then
		log "make client $KEYCLOAK_SETUP_CLIENT of realm $KEYCLOAK_REALM by hand, as $KEYCLOAK_SETUP_MANUAL_STEPS_SOURCE of the otterscale chart says. Here <release> is $KEYCLOAK_SETUP_RELEASE, <namespace> is $KEYCLOAK_SETUP_NAMESPACE, <keycloak> is $KEYCLOAK_SETUP_KEYCLOAK (so the client's Secret is $KEYCLOAK_SETUP_CLIENT_SECRET_NAME), and <console> is $KEYCLOAK_CONSOLE_URL:"
		cat "$KEYCLOAK_SETUP_MANUAL_STEPS"
	else
		log "$FIX_HINT"
	fi
	log "FAILED: $(<"$ERROR_FILE")"
	exit 1
}

main
