# shellcheck shell=bash

KCADM=/opt/keycloak/bin/kcadm.sh
KCADM_CONFIG=/tmp/kcadm.config
ERROR_FILE=/tmp/keycloak.error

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

kcadm() { "$KCADM" "$@" --config "$KCADM_CONFIG" </dev/null; }
realm_kcadm() { kcadm "$@" -r "$KEYCLOAK_REALM"; }

# kcadm.sh logs in again by itself when the token runs out.
log_in() {
	kcadm config credentials --server "$KEYCLOAK_URL" --realm "$KEYCLOAK_REALM" --client "$KEYCLOAK_SETUP_CLIENT"
}
