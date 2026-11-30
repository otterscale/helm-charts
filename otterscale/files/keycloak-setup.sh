#!/bin/bash
# Brings an existing Keycloak realm to the settings in the plan, which
# templates/keycloak-setup-job.yaml takes from files/keycloak-realm.json:
# --import-realm seeds only a realm that does not exist yet, so a realm from an
# earlier chart never gets them otherwise. Checks each setting first and
# changes only what differs, so a run against a realm that has them changes
# nothing. Runs in Keycloak's own image, for kcadm.sh.
#
# Environment: KEYCLOAK_URL, KEYCLOAK_REALM, KEYCLOAK_ADMIN_USER,
# KC_CLI_PASSWORD (the admin password, which kcadm.sh reads by itself),
# KEYCLOAK_ADMIN_SECRET and KEYCLOAK_SETUP_LOG_COMMAND (named in messages only),
# KEYCLOAK_WAIT_SECONDS, KEYCLOAK_SETUP_PLAN.
#
# The plan has one setting per line, tab-separated:
#   mapper <clientId> <name> <protocol> <protocolMapper> <key=value>...
#   group-role <group> <clientId> <role>
set -uo pipefail

KCADM=/opt/keycloak/bin/kcadm.sh
KCADM_CONFIG=/tmp/kcadm.config
ERROR_FILE=/tmp/keycloak-setup.error
ATTEMPTS=3
RETRY_SECONDS=10
HTTP_TIMEOUT_SECONDS=10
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

login() {
	local out
	out=$(kcadm config credentials --server "$KEYCLOAK_URL" --realm master --user "$KEYCLOAK_ADMIN_USER" 2>&1) ||
		fail "log in to Keycloak" "${out##*$'\n'}. The job logs in as $KEYCLOAK_ADMIN_USER of the master realm with KC_BOOTSTRAP_ADMIN_PASSWORD from Secret $KEYCLOAK_ADMIN_SECRET; Keycloak takes that password only when it first creates the admin, so if the password was changed in Keycloak since, put the current one in that Secret"
}

# client_uuid CLIENT_ID: Keycloak's id of the client.
client_uuid() {
	local uuid
	uuid=$(must "find client $1" realm_kcadm get clients -q "clientId=$1" --fields id --format csv --noquotes) || exit 1
	[[ -n $uuid ]] || fail "find client $1" "realm $KEYCLOAK_REALM has no client $1"
	printf '%s' "$uuid"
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

# configure DEADLINE: one run through the plan.
configure() {
	local fields
	wait_for_keycloak "$1"
	login
	must "find realm $KEYCLOAK_REALM" kcadm get "realms/$KEYCLOAK_REALM" --fields realm >/dev/null || exit 1
	while IFS=$'\t' read -r -a fields; do
		case ${fields[0]-} in
		mapper) ensure_mapper "${fields[@]:1}" ;;
		group-role) ensure_group_role "${fields[@]:1}" ;;
		'') ;;
		*) fail "read the plan" "unknown setting ${fields[0]}" ;;
		esac
	done <"$KEYCLOAK_SETUP_PLAN"
}

# Keycloak can stop answering mid-run while an upgrade replaces its pod, so a
# failed run is tried again, waiting for Keycloak again until the same deadline.
main() {
	local deadline=$((SECONDS + KEYCLOAK_WAIT_SECONDS)) attempt
	for ((attempt = 1; attempt <= ATTEMPTS; attempt++)); do
		rm -f "$ERROR_FILE"
		if (configure "$deadline"); then
			log "done: realm $KEYCLOAK_REALM has every setting"
			exit 0
		fi
		[[ -s $ERROR_FILE ]] || printf 'stopped by an unexpected error, see the lines above\n' >"$ERROR_FILE"
		((attempt < ATTEMPTS && SECONDS < deadline)) || break
		log "attempt $attempt of $ATTEMPTS: $(<"$ERROR_FILE")"
		sleep "$RETRY_SECONDS"
	done
	log "FAILED: $(<"$ERROR_FILE")"
	log "$FIX_HINT"
	exit 1
}

main
