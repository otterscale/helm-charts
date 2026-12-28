#!/bin/bash
set -uo pipefail

LOG_NAME=keycloak-setup
KCADM_TIMEOUT_SECONDS=60
# shellcheck source=keycloak-common.sh
. "${BASH_SOURCE[0]%/*}/common.sh"

ADMIN_KCADM_CONFIG=/tmp/kcadm-admin.config
NO_LOGIN_FILE=/tmp/keycloak-setup.no-login
ATTEMPTS=3
RETRY_SECONDS=10
HTTP_TIMEOUT_SECONDS=10
REALM_MANAGEMENT=$KEYCLOAK_REALM_MANAGEMENT
FIX_HINT="Helm shows only that the job failed; this log has the reason: $KEYCLOAK_SETUP_LOG_COMMAND. Fix the cause and upgrade again, or set it by hand and turn this job off with keycloakSetup.enabled=false: see \"Keycloak setup job\" in the README.md of the otterscale chart."

admin_kcadm_bare() { timed_kcadm "$@" --config "$ADMIN_KCADM_CONFIG"; }
# shellcheck disable=SC2317,SC2329 # called through must and id_of
admin_kcadm() { admin_kcadm_bare "$@" -r "$KEYCLOAK_REALM"; }

# By bash's /dev/tcp, since the image has no curl. Prints why when it fails.
keycloak_answers() {
	local url=$KEYCLOAK_URL/realms/master rest hostport path host port got
	rest=${url#http://}
	hostport=${rest%%/*}
	path=/${rest#*/}
	host=${hostport%:*}
	port=${hostport##*:}
	[[ $port == "$hostport" ]] && port=80
	# shellcheck disable=SC2016 # expanded by the inner bash
	got=$(timeout "$HTTP_TIMEOUT_SECONDS" bash -c '
		exec 3<>"/dev/tcp/$0/$1" || exit 1
		printf "GET %s HTTP/1.0\r\nHost: %s\r\nConnection: close\r\n\r\n" "$2" "$0" >&3
		read -r _ status _ <&3 && printf "HTTP %s" "$status"' "$host" "$port" "$path" 2>&1)
	got=${got%%$'\n'*}
	case $got in
	"HTTP 200") return ;;
	"HTTP "*) printf "%s, not 200, from %s; Keycloak's log has the reason: %s" "$got" "$url" "$KEYCLOAK_LOG_COMMAND" ;;
	*) printf 'no answer from %s (%s)' "$url" "${got:-it sent nothing within ${HTTP_TIMEOUT_SECONDS}s, or hung up}" ;;
	esac
	return 1
}

wait_for_keycloak() {
	local answer
	log "waiting for Keycloak at $KEYCLOAK_URL"
	until answer=$(keycloak_answers); do
		if ((SECONDS >= $1)); then
			fail "wait for Keycloak" "not ready within ${KEYCLOAK_WAIT_SECONDS}s (keycloakSetup.waitSeconds): $answer"
		fi
		sleep 5
	done
}

id_of() {
	"$1" get clients -q "clientId=$2" --fields id --format csv --noquotes
}

cannot_tell() {
	printf 'it cannot tell whether it holds %s of %s (%s)' \
		"$KEYCLOAK_SETUP_CLIENT_ROLES" "$REALM_MANAGEMENT" "${1##*$'\n'}"
}

client_ready() {
	local out cid user rm have role missing=()
	out=$(log_in 2>&1) || {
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

json_string() {
	local s=${1//\\/\\\\}
	printf '"%s"' "${s//\"/\\\"}"
}

# Keycloak does not make a scope default while the client has it as optional: it
# answers success and changes nothing.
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

login() {
	local why admin answer
	if why=$(client_ready); then
		log "logged in as client $KEYCLOAK_SETUP_CLIENT"
		return
	fi
	log "client $KEYCLOAK_SETUP_CLIENT is not ready ($why); logging in as $KEYCLOAK_ADMIN_USER of the master realm to check it"
	admin=$(admin_kcadm_bare config credentials --server "$KEYCLOAK_URL" --realm master \
		--user "$KEYCLOAK_ADMIN_USER" </dev/null 2>&1)
	case $? in
	0) ;;
	124) fail "log in to Keycloak" "${admin##*$'\n'}" ;;
	*)
		answer=$(keycloak_answers) || fail "log in to Keycloak" "${admin##*$'\n'}, and then $answer"
		: >"$NO_LOGIN_FILE"
		fail "log in to Keycloak" "client $KEYCLOAK_SETUP_CLIENT is not ready ($why; secret from Secret $KEYCLOAK_SETUP_CLIENT_SECRET_NAME), and $KEYCLOAK_ADMIN_USER of the master realm cannot log in to repair it (${admin##*$'\n'}; password from Secret $KEYCLOAK_ADMIN_SECRET)"
		;;
	esac
	repair_client
	rm -f "$ADMIN_KCADM_CONFIG"
	why=$(client_ready) || fail "log in as client $KEYCLOAK_SETUP_CLIENT" "still, after the repair: $why"
	log "logged in as client $KEYCLOAK_SETUP_CLIENT"
}

client_uuid() {
	local uuid
	uuid=$(must "find client $1" id_of realm_kcadm "$1") || exit 1
	[[ -n $uuid ]] || fail "find client $1" "realm $KEYCLOAK_REALM has no client $1"
	printf '%s' "$uuid"
}

client_role() {
	local cid
	cid=$(client_uuid "$1") || exit 1
	must "find role $2 of client $1" realm_kcadm get "clients/$cid/roles/$2" --fields id --format csv --noquotes
}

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

ensure_no_mapper() {
	local client=$1 name=$2 type=$3 cid mappers row mapper_id='' other=''
	cid=$(client_uuid "$client") || exit 1
	mappers=$(must "read the mappers of client $client" realm_kcadm get "clients/$cid/protocol-mappers/models" \
		--fields id,name,protocolMapper --format csv --noquotes) || exit 1
	while IFS= read -r row; do
		case ${row#*,} in
		"$name,$type") mapper_id=${row%%,*} ;;
		"$name,"*) other=${row##*,} ;;
		esac
	done <<<"$mappers"
	if [[ -n $other ]]; then
		log "client $client: left mapper $name alone, since this job removes only a $type one, and it is a $other one"
		return
	fi
	if [[ -z $mapper_id ]]; then
		log "client $client: already has no mapper $name"
		return
	fi
	must "remove mapper $name from client $client" realm_kcadm delete \
		"clients/$cid/protocol-mappers/models/$mapper_id" >/dev/null || exit 1
	log "client $client: removed mapper $name"
}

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

ensure_admin_api_scope() {
	local cid
	cid=$(client_uuid "$1") || exit 1
	add_admin_api_scope realm_kcadm "$1" "$cid"
}

service_account() {
	local cid
	cid=$(client_uuid "$1") || exit 1
	must "find the service account of client $1" realm_kcadm get "clients/$cid/service-account-user" \
		--fields id --format csv --noquotes
}

# Once admin permissions are on, Keycloak 26.8.2 refuses this client (403).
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
				"$out. Where the realm's Admin Permissions are on already, Keycloak refuses this client. Give the role as Keycloak's admin: Clients > $client > Service account roles > Assign role"
		log "client $client: gave its service account role $role of $from"
	done
}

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

sorted_list() { sort | paste -sd, -; }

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

# The reason comes last: the pod's termination message is the log's last lines.
main() {
	local deadline=$((SECONDS + KEYCLOAK_WAIT_SECONDS)) attempt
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
