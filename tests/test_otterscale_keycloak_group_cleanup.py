import base64
import copy
import datetime
import hashlib
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(__file__))

from fake_kcadm import HANG_SECONDS  # noqa: E402
from keycloak_script import realm_state, run_script  # noqa: E402
from render import (  # noqa: E402
    container, find, render, render_otterscale, run,
    OTTERSCALE_CHART as CHART, OTTERSCALE_NAMESPACE as NS, OTTERSCALE_RELEASE as RELEASE,
    OTTERSCALE_REQUIRED as REQUIRED,
)

CLEANUP = f"{RELEASE}-keycloak-group-cleanup"
SETUP = f"{RELEASE}-keycloak-setup"
CHECK = "otterscale-group-check"


def cleanup_pod(docs):
    return find(docs, "CronJob", CLEANUP)["spec"]["jobTemplate"]["spec"]["template"]["spec"]


def check_runs_once_a_day_and_never_twice_at_a_time():
    spec = find(render_otterscale(), "CronJob", CLEANUP)["spec"]
    minute, hour, *rest = spec["schedule"].split()
    assert minute.isdigit() and hour.isdigit() and rest == ["*", "*", "*"], spec["schedule"]
    assert spec["concurrencyPolicy"] == "Forbid", spec["concurrencyPolicy"]
    spec = find(render_otterscale("--set", "keycloakSetup.groupCleanup.schedule=5 1 * * *"), "CronJob", CLEANUP)["spec"]
    assert spec["schedule"] == "5 1 * * *", spec["schedule"]


def check_switches_turn_it_off():
    for off in ("keycloakSetup.groupCleanup.enabled", "keycloakSetup.enabled", "keycloak.enabled"):
        docs = render_otterscale("--set", f"{off}=false")
        assert not [d for d in docs if d["kind"] == "CronJob" and d["metadata"]["name"] == CLEANUP], off
    find(render_otterscale("--set", "keycloakSetup.groupCleanup.enabled=false"), "Job", SETUP)


def check_uses_the_setup_jobs_image_and_client_but_not_the_admin():
    docs = render_otterscale("--set", "keycloak.imagePullSecrets[0].name=pull")
    pod, setup = cleanup_pod(docs), find(docs, "Job", SETUP)["spec"]["template"]["spec"]
    deadline = find(docs, "CronJob", CLEANUP)["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"]
    ours, theirs = container(pod, "keycloak-group-cleanup"), container(setup, "keycloak-setup")
    for field in ("image", "imagePullPolicy", "securityContext"):
        assert ours[field] == theirs[field], (field, ours[field], theirs[field])
    for field in ("imagePullSecrets", "securityContext"):
        assert pod[field] == setup[field], (field, pod[field], setup[field])
    env = {e["name"]: e for e in ours["env"]}
    assert env.pop("KEYCLOAK_DEADLINE_SECONDS")["value"] == str(deadline), deadline
    assert env.pop("KEYCLOAK_CHECK_GROUP")["value"] == CHECK, ours["env"]
    assert env.pop("GROUP_REMOVAL_DAYS")["value"] == "30", ours["env"]
    assert sorted(env) == ["KC_CLI_CLIENT_SECRET", "KEYCLOAK_LOG_COMMAND", "KEYCLOAK_REALM", "KEYCLOAK_SETUP_CLIENT",
                           "KEYCLOAK_URL"], env
    for e in env.values():
        assert e in theirs["env"], e


def check_can_write_to_tmp_only():
    pod = cleanup_pod(render_otterscale())
    c = container(pod, "keycloak-group-cleanup")
    assert c["securityContext"]["readOnlyRootFilesystem"] is True, c["securityContext"]
    tmp = [m["name"] for m in c["volumeMounts"] if m["mountPath"] == "/tmp"]
    assert len(tmp) == 1, c["volumeMounts"]
    assert [v for v in pod["volumes"] if v["name"] == tmp[0] and "emptyDir" in v], pod["volumes"]


def check_name_fits_a_cronjob():
    release = "a" * 45
    names = [d["metadata"]["name"] for d in render(release, CHART, NS, *REQUIRED) if d["kind"] == "CronJob"]
    assert [n for n in names if n.startswith("aaa")], names
    assert all(len(n) <= 52 and not n.endswith("-") for n in names), names


AD = "sAMAccountName,distinguishedName"


def day(ago):
    return (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=ago)).isoformat()


def guid(label):
    """The name Keycloak gives a group by its objectGUID."""
    return base64.b64encode(hashlib.md5(label.encode()).digest()).decode()


def uuid_of(label):
    return str(uuid.UUID(bytes=hashlib.md5(label.encode()).digest()))


def entry(label):
    """A group as the directory has it."""
    return {"cn": label, "samaccountname": label, "objectguid": guid(label),
            "entryuuid": uuid_of(label), "ipauniqueid": uuid_of(label)}


def server(*has, named_by="objectGUID", attributes=AD, added=None, failed=0, answers=True):
    result = {"added": len(has) if added is None else added, "failed": failed}
    config = {"groups.dn": ["OU=Groups"], "groups.path": ["/"], "mode": ["IMPORT"],
              "group.name.ldap.attribute": [named_by], "mapped.group.attributes": [attributes],
              "preserve.group.inheritance": ["true"], "drop.non.existing.groups.during.sync": ["true"]}
    return {"config": {k: v for k, v in config.items() if v != [""]},
            "groups": [entry(label) for label in has], "sync": result if answers else None}


def group(label, since=None, subgroups=0, name=None, **attributes):
    attributes = attributes or {"sAMAccountName": ["team, a"], "distinguishedName": ["CN=team"]}
    if since:
        attributes["missing-since"] = [since]
    name = name or guid(label)
    return {"id": f"id-{label}", "name": name, "path": f"/{name}", "subGroupCount": subgroups, "attributes": attributes}


def realm(servers, groups, **config):
    config = {"bindCredential": ["**********"], "editMode": ["READ_ONLY"],
              "removeInvalidUsersEnabled": ["false"], **config}
    config = {k: v for k, v in config.items() if v}
    state = realm_state(DOCS, RELEASE)
    for name, s in servers.items():
        mapper = {"providerType": "org.keycloak.storage.ldap.mappers.LDAPStorageMapper", "parentId": f"id-{name}"}
        state["components"] += [
            {"id": f"id-{name}", "name": name, "providerId": "ldap",
             "providerType": "org.keycloak.storage.UserStorageProvider", "parentId": "otterscale",
             "config": dict(config)},
            {"id": f"user-{name}", "name": "email", "providerId": "user-attribute-ldap-mapper", **mapper, "config": {}},
            {"id": f"mapper-{name}", "name": "groups", "providerId": "group-ldap-mapper", **mapper,
             "config": s["config"]}]
        state["directories"][f"id-{name}"] = s
    state["groups"] += groups
    return state


def run_cleanup(state, status=0, leaves=(), **env):
    mapper = CHECK in [c["name"] for c in state["components"]]
    got, log, changes, state = run_script(DOCS, cleanup_pod(DOCS), "keycloak-group-cleanup", state, **env)
    assert got == status, (got, log)
    left = [kind for kind in ("components", "groups") if CHECK in [i["name"] for i in state[kind]]]
    assert left == list(leaves), (left, log)
    ours = [c for c in changes if CHECK in c]
    for change in ours:
        if "components" in change:
            mapper = change.startswith("create")
        assert not (mapper and change.startswith("delete groups")), f"the group went before the mapper: {ours}"
    return [c for c in changes if c not in ours], log


def cleanup(servers, *groups, **env):
    return run_cleanup(realm(servers, groups), **env)


def mark(label):
    return f'update groups/id-{label} -s attributes.missing-since=["{day(0)}"]'


def check_marks_then_deletes_a_group_that_is_gone():
    here = {"ad": server("here")}
    for groups, want in [
        ([group("here"), group("gone")], [mark("gone")]),
        ([group("gone", day(29))], []),
        ([group("gone", day(30))], ["delete groups/id-gone"]),
        ([group("here", day(90))], ["update groups/id-here -d attributes.missing-since"]),
        ([group("gone", "last year")], [mark("gone")]),
        ([group("gone", day(30), subgroups=1)], []),
    ]:
        changes, log = cleanup(here, *groups)
        assert changes == want, (groups, changes, log)
    for ago, want in ((4, []), (5, ["delete groups/id-gone"])):
        changes, log = cleanup(here, group("gone", day(ago)), GROUP_REMOVAL_DAYS="5")
        assert changes == want, (ago, changes, log)


def check_leaves_keycloaks_own_groups_alone():
    own = [group("own", description=["made in Keycloak"]), group("half", day(90), sAMAccountName=["half"])]
    changes, log = cleanup({"ad": server("here")}, *own)
    assert changes == [], (changes, log)
    changes, log = cleanup({"ad": server("here", attributes="")}, group("gone", day(90)), *own)
    assert changes == [] and "brings no attributes along" in log, (changes, log)


def check_marks_a_group_renamed_in_keycloak_but_never_deletes_it():
    here = {"ad": server("team")}
    renamed = lambda since: group("team", since, name="The Team")
    twin = {**group("twin"), "name": guid("team"), "path": f"/{guid('team')}"}
    with open(os.path.join(CHART, "README.md")) as f:
        readme = f.read()
    for section in ("A group renamed in Keycloak", "Groups gone from the directory"):
        assert f"\n### {section}\n" in readme, section
    marked = 'update groups/id-team -s attributes.missing-since=["renamed"]'
    for since, want in [(None, [marked]), (day(400), [marked]), ("renamed", [])]:
        changes, log = cleanup(here, renamed(since), twin)
        assert changes == want, (since, changes, log)
        assert '1 groups have the attributes of a directory\'s groups, but no objectGUID or entryUUID as their name: ' \
            '"The Team". They are marked with missing-since, but never deleted.' in log, log
        for section in ("A group renamed in Keycloak", "Groups gone from the directory"):
            assert f'see "{section}"' in log, log
    changes, log = cleanup(here, group("team", "renamed"))
    assert changes == ["update groups/id-team -d attributes.missing-since"] and "it is back" in log, (changes, log)
    changes, log = cleanup(here, group("team", "renamed", name=guid("mistake")))
    assert changes == [mark("team")], (changes, log)
    for other in (server("a", named_by="cn"), server("a", named_by="ipaUniqueID")):
        changes, log = cleanup({**here, "other": other}, renamed(None), renamed(day(90)), twin)
        assert changes == [], (changes, log)
        assert "They are left alone, since a directory has groups with such names" in log, log
    changes, log = cleanup({"ad": server("team", answers=False)}, renamed(None))
    assert changes == [], (changes, log)


def check_deletes_no_group_because_of_a_mapper_with_another_attribute():
    named = [group(n, day(90), name=n) for n in ("team", "harbor-admins")]
    for named_by in ("cn", "", "sAMAccountName", "ipaUniqueID"):
        by_name = server("here", named_by=named_by)
        changes, log = cleanup({"ad": by_name}, group("gone", day(90)), *named)
        assert changes == [] and f"names groups by {named_by or 'cn'}, but this job accepts only objectGUID" in log, (
            named_by, changes, log)
        changes, log = cleanup({"ad": by_name, "other": server("here")}, group("gone", day(90)), *named)
        assert changes == ["delete groups/id-gone"], (named_by, changes, log)
    gone = group("gone", day(30), name=uuid_of("gone"))
    for named_by in ("entryUUID", "OBJECTGUID"):
        changes, log = cleanup({"ldap": server("here", named_by=named_by)}, gone, *named)
        assert changes == [
            "delete groups/id-gone", *(f'update groups/id-{n} -s attributes.missing-since=["renamed"]'
                                       for n in ("team", "harbor-admins"))], (named_by, changes, log)


def check_changes_no_group_when_a_server_cannot_be_read():
    gone = group("gone", day(90)), group("here", day(90))
    for bad in (server("here", answers=False), server("here", failed=1), server(), server("here", added=5)):
        for servers in ({"bad": bad}, {"good": server("here"), "bad": bad}):
            changes, log = cleanup(servers, *gone)
            assert changes == [] and "changed no group" in log, (servers, changes, log)
    servers = {"good": server("here"), "bad": server("here", named_by="cn", answers=False)}
    changes, log = cleanup(servers, *gone)
    assert changes == [] and "changed no group" in log, (changes, log)
    servers = {"good": server("here"), "bad": server("gone", attributes='"sAMAccountName"')}
    changes, log = cleanup(servers, *gone, status=1)
    assert changes == [] and 'FAILED: step "read the mappers of directory bad"' in log, (changes, log)


def check_logs_why_a_server_did_not_sync():
    log = cleanup({"ad": server("here", failed=3)})[1]
    assert "3 groups failed to sync" in log and "kubectl -n " in log, log


def check_logs_the_groups_it_does_not_watch():
    ad = server("a", "b", "deep", attributes=f"{AD},description")
    whole = dict(sAMAccountName=["a"], distinguishedName=["CN=a"], description=["a"])
    old = group("old", day(90), name="old", **whole)
    changes, log = cleanup({"ad": ad}, group("a", **whole), group("b"), group("gone", day(90)), old)
    assert changes == ['update groups/id-old -s attributes.missing-since=["renamed"]'], (changes, log)
    for start, name, end in [
        ("1 groups of the directories are not at the top level", guid("deep"), "Preserve Group Inheritance on"),
        ("1 groups of the directories have no description,", guid("b"), "Sync the groups"),
        ("1 groups have the attributes of a directory's groups, but no objectGUID", "old", "README.md"),
    ]:
        lines = [line for line in log.splitlines() if start in line and f': "{name}"' in line and end in line]
        assert len(lines) == 1, (start, log)
    assert "done: the directories have 3 groups, compared with 2 groups in Keycloak" in log, log
    log = cleanup({"ad": server("a")}, group("a"), group("gone"))[1]
    assert len(log.splitlines()) == 2 and "have 1 groups, compared with 2 groups in Keycloak" in log, log
    line = cleanup({"ad": server(*"abcdefg")})[1].splitlines()[0]
    assert "7 groups of the directories" in line and line.count('==", ') == 4 and '==" and 2 more. ' in line, line


def check_does_not_report_the_groups_of_a_mapper_it_does_not_watch():
    for other in (server("deep", "x", named_by="cn", attributes="cn,entryDN"), server("deep", "x", attributes="")):
        log = cleanup({"ad": server("a"), "other": other}, group("a"),
                      group("x", cn=["x"]), group("named", name="x", cn=["x"]))[1].splitlines()
        assert len(log) == 2 and "directory other: group mapper" in log[0] and "done: " in log[1], log


def check_a_group_of_any_server_is_not_gone():
    servers = {"ad": server("a"), "ldap": server("b", attributes="cn,entryDN")}
    b, c = (group(n, day(30), cn=[n], entryDN=[n]) for n in "bc")
    changes, log = cleanup(servers, group("a"), b, c)
    assert changes == ["update groups/id-b -d attributes.missing-since", "delete groups/id-c"], (changes, log)
    servers = {"ldap": server("a", named_by="entryUUID"), "ipa": server("b", "new", named_by="ipaUniqueID")}
    a, b, c = (group(n, day(30), name=uuid_of(n)) for n in "abc")
    changes, log = cleanup(servers, a, b, c, group("new", name=uuid_of("new")))
    assert changes == [*(f"update groups/id-{n} -d attributes.missing-since" for n in "ab"),
                       "delete groups/id-c"], (changes, log)


def check_keeps_the_users_that_a_search_cannot_find():
    off = 'update components/id-{} -s config."removeInvalidUsersEnabled"=["false"]'
    for value in (["true"], []):
        for servers in ({"a": server("here"), "b": server("x")},
                        {"a": server(named_by="cn"), "b": server(answers=False)}):
            state = realm(servers, [group("here"), group("x")], removeInvalidUsersEnabled=value)
            state["components"].append({"id": "id-other", "name": "other", "providerId": "kerberos",
                                        "parentId": "otterscale",
                                        "providerType": "org.keycloak.storage.UserStorageProvider", "config": {}})
            want = copy.deepcopy(state["components"])
            want[0]["config"]["removeInvalidUsersEnabled"] = want[3]["config"]["removeInvalidUsersEnabled"] = ["false"]
            status, log, changes, after = run_script(DOCS, cleanup_pod(DOCS), "keycloak-group-cleanup", state)
            assert status == 0, log
            changes = [c for c in changes if CHECK not in c]
            assert changes == [off.format("a"), off.format("b")], (value, changes, log)
            said = 'turn off "Remove invalid users during searches" of directory "b": '
            assert said in log and "failed" not in log, (said, log)
            assert after["components"] == want, (after["components"], want)


def check_a_directory_that_refuses_the_setting_is_a_failure():
    state = realm({"ad": server("here")}, [group("gone", day(30))], removeInvalidUsersEnabled=["true"])
    changes, log = run_cleanup(state, status=1, REFUSE="update components/")
    assert changes == ["delete groups/id-gone"] and "FAILED" in log, (changes, log)
    assert 'failed to turn off "Remove invalid users during searches" of directory "ad"' in log and "403" in log, log
    state = realm({"ad": server("here", named_by="cn")}, [], removeInvalidUsersEnabled=["true"])
    changes, log = run_cleanup(state, status=1, REFUSE="update components/")
    assert changes == [] and "FAILED" in log and "done:" not in log, (changes, log)
    state = realm({"ad": server("here")}, [group("gone", day(30))], removeInvalidUsersEnabled=['"on"'])
    changes, log = run_cleanup(state, status=1)
    assert changes == [] and 'FAILED: step "find the directories"' in log, (changes, log)


def check_reads_every_group_of_a_large_server():
    # Keycloak returns 10 subgroups unless asked for more.
    many = [f"team-{n}" for n in range(12)]
    changes, log = cleanup({"ad": server(*many)}, group("gone", day(30)), *[group(n) for n in many])
    assert changes == ["delete groups/id-gone"], (changes, log)


def check_syncs_into_a_group_of_its_own_only():
    state = realm({"ad": server("here")}, [group("here")])
    _, log, changes, state = run_script(DOCS, cleanup_pod(DOCS), "keycloak-group-cleanup", state,
                                        REFUSE="delete components/")
    mappers = [c for c in state["components"] if c["providerId"] == "group-ldap-mapper"]
    assert len(mappers) == 2, (mappers, log)
    theirs, ours = mappers
    config = {**theirs["config"], "groups.path": [f"/{CHECK}"], "mode": ["READ_ONLY"],
              "preserve.group.inheritance": ["false"], "drop.non.existing.groups.during.sync": ["false"]}
    assert ours == {**theirs, "id": f"id-{CHECK}", "name": CHECK, "config": config}, (ours, log)
    assert all(CHECK in c for c in changes), changes


def check_removes_its_mapper_and_group_however_it_ends():
    gone = [group("gone", day(30))]
    children = f"get groups/id-{CHECK}/children"
    changes, log = cleanup({"ad": server("here")}, *gone, status=1, REFUSE=children)
    assert changes == [] and "FAILED" in log, (changes, log)
    changes, log = cleanup({"ad": server("here")}, *gone, status=1, STOP=children)
    assert changes == [] and "stopped by a signal" in log, (changes, log)
    left = realm({"ad": server("here")}, gone)
    left["components"].append({**left["components"][-1], "id": f"id-{CHECK}", "name": CHECK})
    left["groups"].append({**group(CHECK), "name": CHECK, "path": f"/{CHECK}"})
    changes, log = run_cleanup(left)
    assert changes == ["delete groups/id-gone"], (changes, log)


def check_fails_while_its_mapper_is_still_there():
    status, log, _, _ = run_script(DOCS, cleanup_pod(DOCS), "keycloak-group-cleanup",
                                   realm({"ad": server("here", answers=False)}, []), REFUSE="delete components/")
    assert status == 1 and f"{CHECK} may still be in Keycloak" in log and "403" in log, (status, log)


def check_ends_by_itself_when_a_sync_hangs():
    start = time.monotonic()
    changes, log = cleanup({"ad": server("here")}, group("gone", day(30)), status=1, leaves=["groups"],
                           HANG="create user-storage", KEYCLOAK_DEADLINE_SECONDS="665")
    assert time.monotonic() - start < HANG_SECONDS, "the script waited for kcadm.sh"
    assert changes == [] and (
        'FAILED: step "sync the groups of directory ad" failed: the job\'s own time ran out: it has 5s ' in log), (
        changes, log)
    assert f"left group /{CHECK} for the next run to remove" in log, log


def check_failures_are_in_the_log():
    repair = "the setup job of the next upgrade repairs it"
    for refuse, step in (("config credentials", 'log in as client otterscale-keycloak-setup" failed'),
                         ("get components/mapper-ad", "read the group mapper")):
        changes, log = cleanup({"ad": server("here")}, group("gone", day(30)), status=1, REFUSE=refuse)
        assert changes == [] and f'FAILED: step "{step}' in log and "403" in log, (refuse, changes, log)
        assert (repair in log) == (refuse == "config credentials"), log
    log = cleanup({}, status=1, HANG="config credentials", KEYCLOAK_DEADLINE_SECONDS="62")[1]
    assert 'log in as client otterscale-keycloak-setup" failed: the job\'s own time ran out' in log, log
    assert repair not in log, log
    changes, log = cleanup({"ad": server("here")}, group("a", day(30)), group("b", day(30)),
                           status=1, REFUSE="delete groups/id-a")
    assert changes == ["delete groups/id-b"], (changes, log)
    assert f'failed to delete group "{guid("a")}"' in log and "FAILED" in log, log


if __name__ == "__main__":
    DOCS = render_otterscale()
    run([check_runs_once_a_day_and_never_twice_at_a_time, check_switches_turn_it_off,
         check_uses_the_setup_jobs_image_and_client_but_not_the_admin, check_can_write_to_tmp_only,
         check_name_fits_a_cronjob,
         check_marks_then_deletes_a_group_that_is_gone, check_leaves_keycloaks_own_groups_alone,
         check_marks_a_group_renamed_in_keycloak_but_never_deletes_it,
         check_deletes_no_group_because_of_a_mapper_with_another_attribute,
         check_changes_no_group_when_a_server_cannot_be_read, check_logs_why_a_server_did_not_sync,
         check_logs_the_groups_it_does_not_watch,
         check_does_not_report_the_groups_of_a_mapper_it_does_not_watch, check_a_group_of_any_server_is_not_gone,
         check_keeps_the_users_that_a_search_cannot_find, check_a_directory_that_refuses_the_setting_is_a_failure,
         check_reads_every_group_of_a_large_server, check_syncs_into_a_group_of_its_own_only,
         check_removes_its_mapper_and_group_however_it_ends, check_fails_while_its_mapper_is_still_there,
         check_ends_by_itself_when_a_sync_hangs, check_failures_are_in_the_log])
