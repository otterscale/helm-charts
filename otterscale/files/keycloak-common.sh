# shellcheck shell=bash

KCADM=/opt/keycloak/bin/kcadm.sh
KCADM_CONFIG=/tmp/kcadm.config
ERROR_FILE=/tmp/keycloak.error
# At $KEYCLOAK_DEADLINE_SECONDS, Kubernetes deletes the pod and its log.
END=$((KEYCLOAK_DEADLINE_SECONDS - 60))

log() { printf '%s: %s\n' "$LOG_NAME" "$*"; }

fail() {
	printf 'step "%s" failed: %s\n' "$1" "$2" >"$ERROR_FILE"
	exit 1
}

must() {
	local step=$1 out
	shift
	out=$("$@" 2>&1) || fail "$step" "$out"
	printf '%s' "$out"
}

# kcadm.sh has no time limit of its own. Returns 124 when it runs into one here.
timed_kcadm() {
	local start=$SECONDS left=$((END - SECONDS)) limit=$KCADM_TIMEOUT_SECONDS status
	local why="no answer from Keycloak within ${limit}s"
	if ((left < limit)); then
		limit=$left
		why="the job's own time ran out: it has ${END}s for this step and all before it"
	fi
	if ((limit > 0)); then
		timeout -k 5 "$limit" "$KCADM" "$@"
		status=$?
		((status != 0 && SECONDS - start >= limit)) || return "$status"
	fi
	printf '%s\n' "$why" >&2
	return 124
}

kcadm() { timed_kcadm "$@" --config "$KCADM_CONFIG" </dev/null; }
realm_kcadm() { kcadm "$@" -r "$KEYCLOAK_REALM"; }

# kcadm.sh logs in again by itself when the token runs out.
log_in() {
	kcadm config credentials --server "$KEYCLOAK_URL" --realm "$KEYCLOAK_REALM" --client "$KEYCLOAK_SETUP_CLIENT"
}
