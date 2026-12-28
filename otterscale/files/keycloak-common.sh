# Shared by the scripts that work on Keycloak as the setup client: what they
# print, how they fail, and kcadm.sh. A script sets LOG_NAME and sources it.
# shellcheck shell=bash
#
# Environment: KEYCLOAK_URL, KEYCLOAK_REALM, KEYCLOAK_SETUP_CLIENT (the
# client), KC_CLI_CLIENT_SECRET (its secret, which kcadm.sh reads by itself).

KCADM=/opt/keycloak/bin/kcadm.sh
KCADM_CONFIG=/tmp/kcadm.config
ERROR_FILE=/tmp/keycloak.error

log() { printf '%s: %s\n' "$LOG_NAME" "$*"; }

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

# Not from stdin, which is what a caller's loop reads.
kcadm() { "$KCADM" "$@" --config "$KCADM_CONFIG" </dev/null; }
realm_kcadm() { kcadm "$@" -r "$KEYCLOAK_REALM"; }

# log_in: as the setup client. kcadm.sh logs in again by itself when the token
# runs out.
log_in() {
	kcadm config credentials --server "$KEYCLOAK_URL" --realm "$KEYCLOAK_REALM" --client "$KEYCLOAK_SETUP_CLIENT"
}
