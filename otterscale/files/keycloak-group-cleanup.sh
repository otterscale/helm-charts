#!/bin/bash
# Deletes the Keycloak groups that came from a directory (AD or LDAP) and have
# been gone from it for MISSING_DAYS days in a row. The directory's own group
# sync should not delete groups: a directory it cannot read for a moment would
# then lose every role that its groups hold.
#
# The first run that misses a group writes the date to the group's attribute
# MISSING. A later run removes the date when the group is back, or deletes the
# group when the date is old enough. A run changes nothing when it cannot tell
# which groups are gone: when a directory did not sync, or synced no group.
#
# It never connects to a directory itself. For each group mapper, it has
# Keycloak sync a copy of the mapper into an empty group, CHECK, reads the
# names there, and removes both. The next run removes what a stopped one left.
#
# A group counts as one from a directory when it is at the top level and has
# every attribute that a group mapper brings along. Any other group, such as
# Harbor's admin group, is left alone.
#
# Environment: that of common.sh.
set -uo pipefail

LOG_NAME=keycloak-group-cleanup
# shellcheck source=keycloak-common.sh
. "${BASH_SOURCE[0]%/*}/common.sh"

# The dashboard reads the attribute: a UTC date, YYYY-MM-DD.
MISSING=missing-since
MISSING_DAYS=30
CHECK=otterscale-group-check
MAPPER_FILE=/tmp/keycloak-group-mapper.json
# Keycloak returns 10 subgroups to a request that sets no max.
MAX=1000000

TODAY=$(date -u +%F)

declare -a mappers=() # <directory's id> <group mapper's id> <directory's name>
declare -a brought=() # the attributes that a group mapper brings along
declare -A seen=()    # the names of the groups that the directories have now
checking=''           # set while CHECK may exist
failed=0              # changes that Keycloak refused

# remove_check: the mapper first. Without its group, it would sync into the top
# level, where the real groups are.
remove_check() {
	local ids id path
	ids=$(must "find group mapper $CHECK" realm_kcadm get components -q "name=$CHECK" \
		--fields id --format csv --noquotes) || exit 1
	for id in $ids; do
		must "remove group mapper $CHECK" realm_kcadm delete "components/$id" >/dev/null || exit 1
	done
	ids=$(must "find group /$CHECK" realm_kcadm get groups -q exact=true -q "search=$CHECK" \
		--fields id,path --format csv --noquotes) || exit 1
	while IFS=, read -r id path; do
		[[ $path == "/$CHECK" ]] || continue
		must "remove group /$CHECK" realm_kcadm delete "groups/$id" >/dev/null || exit 1
	done <<<"$ids"
	checking=''
}

# find_mappers: fills mappers and brought.
find_mappers() {
	local directories id name rows row attributes
	directories=$(must "find the directories" realm_kcadm get components \
		-q type=org.keycloak.storage.UserStorageProvider --fields id,name --format csv --noquotes) || exit 1
	while IFS=, read -r id name; do
		[[ -n $id ]] || continue
		rows=$(must "read the mappers of directory $name" realm_kcadm get components -q "parent=$id" \
			--fields 'id,providerId,config(mapped.group.attributes),name' --format csv) || exit 1
		while IFS= read -r row; do
			[[ $row =~ ^\"([^\"]+)\",\"group-ldap-mapper\",(\"([^\"]*)\")?,(.*)$ ]] || continue
			mappers+=("$id ${BASH_REMATCH[1]} $name")
			attributes=${BASH_REMATCH[3]//,/ }
			if [[ -n ${attributes// /} ]]; then
				brought+=("$attributes")
			else
				log "directory $name: group mapper ${BASH_REMATCH[4]} brings no attributes along, so its groups look like Keycloak's own and are left alone"
			fi
		done <<<"$rows"
	done <<<"$directories"
}

# see_groups DIRECTORY MAPPER NAME: adds what the mapper finds in the directory
# now to seen. Prints why and returns 1 when that cannot tell which groups are
# gone.
see_groups() {
	local directory=$1 mapper=$2 name=$3 group check result added names line count=0
	checking=1
	group=$(must "add group /$CHECK" realm_kcadm create groups -s "name=$CHECK" -i) || exit 1
	must "read the group mapper of directory $name" realm_kcadm get "components/$mapper" \
		--fields 'providerId,providerType,parentId,config(*)' >"$MAPPER_FILE" || exit 1
	check=$(must "add group mapper $CHECK" realm_kcadm create components -f "$MAPPER_FILE" -s "name=$CHECK" \
		-s "config.\"groups.path\"=[\"/$CHECK\"]" -s 'config."mode"=["READ_ONLY"]' \
		-s 'config."preserve.group.inheritance"=["false"]' \
		-s 'config."drop.non.existing.groups.during.sync"=["false"]' -i) || exit 1
	result=$(realm_kcadm create "user-storage/$directory/mappers/$check/sync?direction=fedToKeycloak" \
		-o --fields added,failed 2>&1)
	if ! [[ ${result//[[:space:]]/} =~ ^\{\"added\":([0-9]+),\"failed\":0\}$ ]]; then
		log "directory $name did not sync: $result"
		return 1
	fi
	added=${BASH_REMATCH[1]}
	names=$(must "read the groups of /$CHECK" realm_kcadm get "groups/$group/children" -q "max=$MAX" \
		--fields name) || exit 1
	while IFS= read -r line; do
		[[ $line == '  "name" : '* ]] || continue
		seen[${line#*: }]=1
		((count += 1))
	done <<<"$names"
	remove_check
	if ((count == 0 || count < added)); then
		log "directory $name synced $added groups, and Keycloak has $count of them"
		return 1
	fi
}

# change WHAT KCADM_ARGUMENT...: one change to one group. One that fails does not
# keep the other groups from theirs.
change() {
	local what=$1 out
	shift
	if out=$(realm_kcadm "$@" 2>&1); then
		log "$what"
	else
		log "failed to $what: $out"
		((failed += 1))
	fi
}

# origin: the attributes that a group mapper brought along to the group in has,
# with their values. Fails when no mapper brought the group.
origin() {
	local attributes attribute values
	for attributes in "${brought[@]}"; do
		values=''
		for attribute in $attributes; do
			[[ -n ${has[$attribute]-} ]] || continue 2
			values+=" $attribute ${has[$attribute]}"
		done
		printf '%s' "$values"
		return
	done
	return 1
}

# judge ID NAME SUBGROUPS: does to the group what seen and its attributes (has)
# ask for.
judge() {
	local id=$1 name=$2 subgroups=$3 label since start
	label=$(origin) || return 0
	label="group $name,$label"
	since=${has[$MISSING]-}
	if [[ -n ${seen[$name]-} ]]; then
		[[ -z $since ]] || change "unmark $label: it is back" update "groups/$id" -d "attributes.$MISSING"
		return
	fi
	# [ "2026-12-28" ], or something else that a person put there.
	if ! [[ $since =~ ^\[\ \"([0-9]{4}-[0-9]{2}-[0-9]{2})\"\ \]$ ]] ||
		! start=$(date -ud "${BASH_REMATCH[1]}" +%s 2>/dev/null); then
		change "mark $label: missing since $TODAY" update "groups/$id" -s "attributes.$MISSING=[\"$TODAY\"]"
		return
	fi
	(($(date -ud "$TODAY" +%s) - start >= MISSING_DAYS * 86400)) || return 0
	if ((subgroups > 0)); then
		log "leave $label: missing since $since, but its $subgroups subgroups would go with it"
		return
	fi
	change "delete $label: missing since $since" delete "groups/$id"
}

# judge_groups: every top-level group. Reads Keycloak's JSON, which has one field
# on each line: a value may hold a comma, and an attribute more than one value.
judge_groups() {
	local groups line id='' name='' subgroups=0
	local -A has=()
	groups=$(must "read the groups" realm_kcadm get groups -q "max=$MAX" -q briefRepresentation=false \
		--fields 'id,name,subGroupCount,attributes(*)') || exit 1
	while IFS= read -r line; do
		line=${line%,}
		case $line in
		'  "id" : '*)
			id=${line#*: \"}
			id=${id%\"}
			;;
		'  "name" : '*) name=${line#*: } ;;
		'  "subGroupCount" : '*) subgroups=${line#*: } ;;
		'    "'*)
			line=${line#*\"}
			has[${line%%\"*}]=${line#*: }
			;;
		'}'*)
			judge "$id" "$name" "$subgroups"
			id='' name='' subgroups=0 has=()
			;;
		esac
	done <<<"$groups"
}

finish() {
	local status=$?
	# Not where the command that ended the run sent its output.
	exec >&3
	((status == 0)) || log "FAILED: $(<"$ERROR_FILE")"
	if [[ -n $checking ]] && ! (remove_check); then
		log "$CHECK may still be in Keycloak, and the next run removes it: $(<"$ERROR_FILE")"
		status=1
	fi
	exit "$status"
}

main() {
	local entry directory mapper name
	exec 3>&1
	trap finish EXIT
	trap 'fail "clean up the groups" "stopped by a signal"' TERM
	must "log in as client $KEYCLOAK_SETUP_CLIENT, which the setup job of the next upgrade repairs" log_in >/dev/null
	remove_check
	find_mappers
	if ((${#brought[@]} == 0)); then
		log "done: no directory brings groups along that it can tell from Keycloak's own"
		return
	fi
	for entry in "${mappers[@]}"; do
		read -r directory mapper name <<<"$entry"
		if ! see_groups "$directory" "$mapper" "$name"; then
			log "done: changed nothing, since it cannot tell today which groups are gone"
			return
		fi
	done
	judge_groups
	((failed == 0)) || fail "change the groups" "$failed changes failed, see above"
	log "done: the directories have ${#seen[@]} groups"
}

main
