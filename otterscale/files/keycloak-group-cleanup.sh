#!/bin/bash
set -uo pipefail

LOG_NAME=keycloak-group-cleanup
# Long enough to read or remove the groups of a large directory at once.
KCADM_TIMEOUT_SECONDS=300
# shellcheck source=keycloak-common.sh
. "${BASH_SOURCE[0]%/*}/common.sh"

# The plugin in Keycloak lets a directory's group be deleted only with this
# attribute, or inside the group CHECK. It has both names in its code.
MISSING=missing-since
RENAMED=renamed
CHECK=$KEYCLOAK_CHECK_GROUP
MAPPER_FILE=/tmp/keycloak-group-mapper.json
# Keycloak returns 10 subgroups to a request that sets no max.
MAX=1000000
# A sync that hangs leaves this long to remove the mapper.
SPARE_SECONDS=600
SHOWN_NAMES=5

# An objectGUID or an entryUUID as Keycloak writes it. A mapper that named groups
# by cn before leaves its attributes on groups with other names, and Keycloak's
# own group of the same name can be one of them.
IDENTIFIER='^"([0-9A-Za-z+/]{22}==|[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12})"$'

TODAY=$(date -u +%F)
README_SECTION='see "Groups gone from the directory" in the README.md of the otterscale chart'

declare -a mappers=()
declare -a brought=()
declare -A seen=()
declare -A found=()
declare -A lacks=()
declare -a unidentified=()
other_names=''
compared=0
checking=''
late_sync=''
outcome=''
failed=0

remove_check_mapper() {
	local ids id
	ids=$(must "find group mapper $CHECK" realm_kcadm get components -q "name=$CHECK" \
		--fields id --format csv --noquotes) || exit 1
	for id in $ids; do
		must "remove group mapper $CHECK" realm_kcadm delete "components/$id" >/dev/null || exit 1
	done
}

# The mapper first. Without its group, it would sync into the top level, where
# the real groups are.
remove_check() {
	local ids id path
	remove_check_mapper
	ids=$(must "find group /$CHECK" realm_kcadm get groups -q exact=true -q "search=$CHECK" \
		--fields id,path --format csv --noquotes) || exit 1
	while IFS=, read -r id path; do
		[[ $path == "/$CHECK" ]] || continue
		must "remove group /$CHECK" realm_kcadm delete "groups/$id" >/dev/null || exit 1
	done <<<"$ids"
	checking=''
}

# With Keycloak's default, true, one search that cannot read a person deletes the
# person's account, and the access given to that account with it.
keep_directory_users() {
	local rows row
	rows=$(must "find the directories" realm_kcadm get components \
		-q type=org.keycloak.storage.UserStorageProvider \
		--fields 'id,providerId,config(removeInvalidUsersEnabled),name' --format csv) || exit 1
	while IFS= read -r row; do
		[[ $row == *'","ldap",'* ]] || continue
		[[ $row =~ ^\"([^\"]+)\",\"ldap\",(\"([^\"]*)\")?,(.*)$ ]] ||
			fail "find the directories" "cannot read this directory: $row"
		[[ ${BASH_REMATCH[3]} == false ]] ||
			change "turn off \"Remove invalid users during searches\" of directory ${BASH_REMATCH[4]}: it deletes the account of a user whom one search cannot find" \
				update "components/${BASH_REMATCH[1]}" -s 'config."removeInvalidUsersEnabled"=["false"]'
	done <<<"$rows"
}

find_mappers() {
	local directories id name rows row mapper mapper_name named_by mapped
	directories=$(must "find the directories" realm_kcadm get components \
		-q type=org.keycloak.storage.UserStorageProvider --fields id,name --format csv --noquotes) || exit 1
	while IFS=, read -r id name; do
		[[ -n $id ]] || continue
		rows=$(must "read the mappers of directory $name" realm_kcadm get components -q "parent=$id" \
			--fields 'id,providerId,config(group.name.ldap.attribute,mapped.group.attributes),name' --format csv) || exit 1
		while IFS= read -r row; do
			[[ $row == *'","group-ldap-mapper",'* ]] || continue
			[[ $row =~ ^\"([^\"]+)\",\"group-ldap-mapper\",(\"([^\"]*)\")?,(\"([^\"]*)\")?,(.*)$ ]] ||
				fail "read the mappers of directory $name" "cannot read this group mapper: $row"
			mapper=${BASH_REMATCH[1]} named_by=${BASH_REMATCH[3]:-cn}
			mapped=${BASH_REMATCH[5]//[[:space:]]/} mapper_name=${BASH_REMATCH[6]}
			if ! [[ ${named_by,,} =~ ^(objectguid|entryuuid)$ ]]; then
				log "directory $name: group mapper $mapper_name names groups by $named_by, but this job accepts only objectGUID and entryUUID as names that a directory never gives to another group, so it deletes no group because of this mapper; $README_SECTION"
				mapped='' other_names=1
			elif [[ -n $mapped ]]; then
				brought+=("${mapped//,/ }")
			else
				log "directory $name: group mapper $mapper_name brings no attributes along, so its groups look like Keycloak's own and are left alone"
			fi
			# The comma keeps read from skipping an empty list.
			mappers+=("$id $mapper ,$mapped $name")
		done <<<"$rows"
	done <<<"$directories"
}

see_groups() {
	local directory=$1 mapper=$2 mapped=$3 name=$4 group check result status added names line count=0
	checking=1
	group=$(must "add group /$CHECK" realm_kcadm create groups -s "name=$CHECK" -i) || exit 1
	must "read the group mapper of directory $name" realm_kcadm get "components/$mapper" \
		--fields 'providerId,providerType,parentId,config(*)' >"$MAPPER_FILE" || exit 1
	check=$(must "add group mapper $CHECK" realm_kcadm create components -f "$MAPPER_FILE" -s "name=$CHECK" \
		-s "config.\"groups.path\"=[\"/$CHECK\"]" -s 'config."mode"=["READ_ONLY"]' \
		-s 'config."preserve.group.inheritance"=["false"]' \
		-s 'config."drop.non.existing.groups.during.sync"=["false"]' -i) || exit 1
	result=$(END=$((END - SPARE_SECONDS)) KCADM_TIMEOUT_SECONDS=$KEYCLOAK_DEADLINE_SECONDS realm_kcadm create \
		"user-storage/$directory/mappers/$check/sync?direction=fedToKeycloak" -o --fields added,failed 2>&1)
	status=$?
	if ((status == 124)); then
		late_sync=1
		fail "sync the groups of directory $name" "$result"
	fi
	if ! [[ ${result//[[:space:]]/} =~ ^\{\"added\":([0-9]+),\"failed\":([0-9]+)\}$ ]]; then
		log "directory $name did not sync: $result"
		return 1
	fi
	added=${BASH_REMATCH[1]}
	if ((BASH_REMATCH[2] > 0)); then
		log "directory $name: ${BASH_REMATCH[2]} groups failed to sync; Keycloak's log names them: $KEYCLOAK_LOG_COMMAND | grep 'Failed to sync group'"
		return 1
	fi
	names=$(must "read the groups of /$CHECK" realm_kcadm get "groups/$group/children" -q "max=$MAX" \
		--fields name) || exit 1
	while IFS= read -r line; do
		[[ $line == '  "name" : '* ]] || continue
		seen[${line#*: }]=$mapped
		((count += 1))
	done <<<"$names"
	remove_check
	if ((count == 0 || count < added)); then
		log "directory $name synced $added groups, and Keycloak has $count of them"
		return 1
	fi
}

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

judge() {
	local id=$1 name=$2 subgroups=$3 mapped=${seen[$2]-} label since start attribute
	[[ -z $mapped ]] || found[$name]=1
	label=$(origin) || {
		for attribute in ${mapped//,/ }; do
			[[ -n ${has[$attribute]-} ]] || lacks[$attribute]+=$name$'\n'
		done
		return 0
	}
	label="group $name,$label"
	since=${has[$MISSING]-}
	((compared += 1))
	if [[ -n $mapped ]]; then
		[[ -z $since ]] || change "unmark $label: it is back" update "groups/$id" -d "attributes.$MISSING"
		return
	fi
	if ! [[ $name =~ $IDENTIFIER ]]; then
		# No day here: with a mistake in the name that repairs the group, the next
		# run would take the day for the one since when the group is missing.
		unidentified+=("$name")
		[[ -n $other_names || $since == "[ \"$RENAMED\" ]" ]] ||
			change "mark $label: its name is no objectGUID or entryUUID, so the directory no longer gives it members" \
				update "groups/$id" -s "attributes.$MISSING=[\"$RENAMED\"]"
		return
	fi
	if ! [[ $since =~ ^\[\ \"([0-9]{4}-[0-9]{2}-[0-9]{2})\"\ \]$ ]] ||
		! start=$(date -ud "${BASH_REMATCH[1]}" +%s 2>/dev/null); then
		change "mark $label: missing since $TODAY" update "groups/$id" -s "attributes.$MISSING=[\"$TODAY\"]"
		return
	fi
	(($(date -ud "$TODAY" +%s) - start >= GROUP_REMOVAL_DAYS * 86400)) || return 0
	if ((subgroups > 0)); then
		log "leave $label: missing since $since, but its $subgroups subgroups would go with it"
		return
	fi
	change "delete $label: missing since $since" delete "groups/$id"
}

# Reads Keycloak's JSON, which has one field on each line: a value may hold a
# comma, and an attribute more than one value.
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

first_of() {
	local shown
	printf -v shown '%s, ' "${@:1:SHOWN_NAMES}"
	printf '%s' "${shown%, }"
	(($# <= SHOWN_NAMES)) || printf ' and %s more' "$(($# - SHOWN_NAMES))"
}

report_unwatched() {
	local name attribute names=() left="left alone, since a directory has groups with such names; $README_SECTION"
	for name in "${!seen[@]}"; do
		# A mapper whose groups are not watched has no attributes here.
		[[ ${seen[$name]} == , || -n ${found[$name]-} ]] || names+=("$name")
	done
	if ((${#names[@]} > 0)); then
		log "${#names[@]} groups of the directories are not at the top level in Keycloak, the only one this job reads: $(first_of "${names[@]}"). They did not sync yet, or their mapper has Preserve Group Inheritance on, or a Groups Path other than /"
	fi
	for attribute in "${!lacks[@]}"; do
		mapfile -t names <<<"${lacks[$attribute]%$'\n'}"
		log "${#names[@]} groups of the directories have no $attribute, so they look like Keycloak's own: $(first_of "${names[@]}"). Sync the groups if the attribute was added to Mapped Group Attributes since the last sync, or take it out if not every group has it"
	done
	if ((${#unidentified[@]} > 0)); then
		[[ -n $other_names ]] ||
			left="marked with $MISSING, but never deleted. Someone renamed them in Keycloak while it ran without the plugin or while Mapped Group Attributes had neither distinguishedName nor entryDN, or a group mapper named groups by another attribute before; see \"Changing a group of a directory\" in the README.md of the otterscale chart. Never rename or delete the Harbor admin group"
		log "${#unidentified[@]} groups have the attributes of a directory's groups, but no objectGUID or entryUUID as their name: $(first_of "${unidentified[@]}"). They are $left"
	fi
}

finish() {
	local status=$? remove=remove_check
	# Not where the command that ended the run sent its output.
	exec >&3
	((status == 0)) || log "FAILED: $(<"$ERROR_FILE")"
	if [[ -n $late_sync ]]; then
		remove=remove_check_mapper
		log "left group /$CHECK for the next run to remove: Keycloak may still be syncing, and without this group it would sync into the top level"
	fi
	if [[ -n $checking ]] && ! ("$remove"); then
		log "$CHECK may still be in Keycloak, and the next run removes it: $(<"$ERROR_FILE")"
		status=1
	fi
	exit "$status"
}

clean_up_groups() {
	local entry directory mapper mapped name
	remove_check
	find_mappers
	if ((${#brought[@]} == 0)); then
		outcome="no directory has a group mapper whose groups it can tell apart"
		return
	fi
	for entry in "${mappers[@]}"; do
		read -r directory mapper mapped name <<<"$entry"
		if ! see_groups "$directory" "$mapper" "$mapped" "$name"; then
			outcome="changed no group, since it cannot tell today which groups are gone"
			return
		fi
	done
	judge_groups
	report_unwatched
	outcome="the directories have ${#seen[@]} groups, compared with $compared groups in Keycloak"
}

main() {
	local out
	exec 3>&1
	trap finish EXIT
	trap 'fail "clean up the groups" "stopped by a signal"' TERM
	out=$(log_in 2>&1) || {
		(($? == 124)) ||
			log "could not log in. If Keycloak refused client $KEYCLOAK_SETUP_CLIENT, the setup job of the next upgrade repairs it; $README_SECTION"
		fail "log in as client $KEYCLOAK_SETUP_CLIENT" "$out"
	}
	keep_directory_users
	clean_up_groups
	((failed == 0)) || fail "change the directories or their groups" "$failed changes failed, see above"
	log "done: $outcome"
}

main
