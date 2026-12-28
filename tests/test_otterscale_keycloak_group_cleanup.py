"""otterscale runs a CronJob that deletes the Keycloak groups of an AD or LDAP
server that have been gone from it for 30 days. These tests check what the
CronJob is given, and which groups files/keycloak-group-cleanup.sh changes:
it runs here against a stand-in for kcadm.sh that prints what Keycloak 26.8.2
does."""
import datetime
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))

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


def cleanup_scripts(docs):
    """The files next to the script the CronJob runs, and the script's name."""
    pod = cleanup_pod(docs)
    c = container(pod, "keycloak-group-cleanup")
    folder, script = os.path.split(c["command"][-1])
    assert c["command"][:-1] == ["/bin/bash"], c["command"]
    volume = [m["name"] for m in c["volumeMounts"] if m["mountPath"] == folder]
    config = [v["configMap"]["name"] for v in pod["volumes"] if [v["name"]] == volume]
    assert len(config) == 1, pod["volumes"]
    return find(docs, "ConfigMap", config[0])["data"], script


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
    ours, theirs = container(pod, "keycloak-group-cleanup"), container(setup, "keycloak-setup")
    for field in ("image", "imagePullPolicy", "securityContext"):
        assert ours[field] == theirs[field], (field, ours[field], theirs[field])
    for field in ("imagePullSecrets", "securityContext"):
        assert pod[field] == setup[field], (field, pod[field], setup[field])
    env = {e["name"]: e for e in ours["env"]}
    assert sorted(env) == ["KC_CLI_CLIENT_SECRET", "KEYCLOAK_REALM", "KEYCLOAK_SETUP_CLIENT", "KEYCLOAK_URL"], env
    for e in env.values():
        assert e in theirs["env"], e


def check_name_fits_a_cronjob():
    # Kubernetes refuses a CronJob name longer than 52 characters.
    release = "a" * 45
    names = [d["metadata"]["name"] for d in render(release, CHART, NS, *REQUIRED) if d["kind"] == "CronJob"]
    assert [n for n in names if n.startswith("aaa")], names
    assert all(len(n) <= 52 and not n.endswith("-") for n in names), names


# --- What the script does -------------------------------------------------

AD = "sAMAccountName,distinguishedName"
KCADM = '''#!/usr/bin/env python3
"""Answers what the script reads from Keycloak, and records what it changes."""
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
servers = json.load(open(here + "/servers.json"))
def server(): return next(s for s in servers if s in open(here + "/copied").read())
if args[1] == os.environ.get("REFUSE"): sys.exit("HTTP 403 Forbidden")
if args[0] == "config": pass
elif args[0] == "get" and "type=org.keycloak.storage.UserStorageProvider" in args:
    print("\\n".join(f"id-{s},{s}" for s in servers))
elif args[0] == "get" and any(a.startswith("parent=") for a in args):
    s = next(a for a in args if a.startswith("parent=id-"))[len("parent=id-"):]
    a = servers[s]["attributes"]
    print(f'"user-{s}","user-attribute-ldap-mapper",,"email"')
    print(f'"mapper-{s}","group-ldap-mapper",' + (f'"{a}"' if a else "") + ',"groups"')
elif args[0] == "get" and args[1] in ("components", "groups") and "briefRepresentation=false" not in args: pass
elif args[0] == "get" and args[1].startswith("components/"): print(json.dumps({"parentId": args[1]}))
elif args[:2] == ["create", "groups"]: print("check-group")
elif args[:2] == ["create", "components"]:
    open(here + "/copied", "w").write(open(args[args.index("-f") + 1]).read()); print("check-mapper")
elif args[0] == "create":
    if servers[server()]["sync"] is None: sys.exit("UnknownError")
    print(servers[server()]["sync"])
elif args[0] == "get" and args[1] == "groups/check-group/children":
    print(servers[server()]["groups"])
elif args[0] == "get": print(open(here + "/groups").read())
if args[0] in ("update", "delete"):
    open(here + "/changes", "a").write(" ".join(args[:args.index("-r")]) + "\\n")
'''


def day(ago):
    return (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=ago)).isoformat()


def printed(value, indent=""):
    """JSON the way kcadm.sh prints it: a field on each line, a list on one."""
    if isinstance(value, dict):
        fields = [f"{indent}  {json.dumps(k)} : {printed(v, indent + '  ')}" for k, v in value.items()]
        return "{\n" + ",\n".join(fields) + f"\n{indent}}}"
    if isinstance(value, list):
        return "[ " + ", ".join(printed(v, indent) for v in value) + " ]"
    return json.dumps(value)


def server(*has, attributes=AD, added=None, failed=0, answers=True):
    """One that has these groups, and says that it added so many of them."""
    result = {"added": len(has) if added is None else added, "failed": failed}
    return {"groups": printed([{"name": n} for n in has]), "attributes": attributes,
            "sync": printed(result) if answers else None}


def group(name, since=None, subgroups=0, **attributes):
    attributes = attributes or {"sAMAccountName": ["team, a"], "distinguishedName": ["CN=team"]}
    if since:
        attributes["missing-since"] = [since]
    return {"id": f"0-{name}", "name": name, "subGroupCount": subgroups, "attributes": attributes}


def cleanup(servers, *groups, refuse="", status=0):
    """Runs the script on a Keycloak with these servers and top-level groups,
    which refuses requests for the path refuse. Returns what it changed besides
    its own mapper and group, and its log."""
    data, script = SCRIPTS
    with tempfile.TemporaryDirectory() as tmp:
        def write(name, text):
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
        for name in (script, "common.sh"):
            # Nothing of the script changes but where its files are.
            text = data[name].replace("=/tmp/", f"={tmp}/").replace("/opt/keycloak/bin/kcadm.sh", f"{tmp}/kcadm")
            write(name, text)
        write("kcadm", KCADM)
        os.chmod(os.path.join(tmp, "kcadm"), 0o755)
        write("servers.json", json.dumps(servers))
        write("groups", printed(list(groups)))
        write("changes", "")
        env = {"PATH": os.environ["PATH"], "KEYCLOAK_URL": "http://keycloak", "KEYCLOAK_REALM": "otterscale",
               "KEYCLOAK_SETUP_CLIENT": "setup", "KC_CLI_CLIENT_SECRET": "secret", "REFUSE": refuse}
        r = subprocess.run(["bash", os.path.join(tmp, script)], env=env, capture_output=True, text=True)
        assert r.returncode == status and not r.stderr, (r.returncode, r.stdout, r.stderr)
        with open(os.path.join(tmp, "changes")) as f:
            changes = [c for c in f.read().splitlines() if "check-" not in c]
    return changes, r.stdout


def check_marks_then_deletes_a_group_that_is_gone():
    here = {"ad": server("here")}
    mark = lambda name: f'update groups/0-{name} -s attributes.missing-since=["{day(0)}"]'
    for groups, want in [
        ([group("here"), group("gone")], [mark("gone")]),
        ([group("gone", day(29))], []),
        ([group("gone", day(30))], ["delete groups/0-gone"]),
        ([group("here", day(90))], ["update groups/0-here -d attributes.missing-since"]),
        # What a person wrote there does not count as 30 days.
        ([group("gone", "last year")], [mark("gone")]),
        # Its subgroups would go with it.
        ([group("gone", day(30), subgroups=1)], []),
    ]:
        changes, log = cleanup(here, *groups)
        assert changes == want, (groups, changes, log)


def check_leaves_keycloaks_own_groups_alone():
    own = [group("harbor_admin", description=["made by the chart"]), group("half", day(90), sAMAccountName=["half"])]
    changes, log = cleanup({"ad": server("here")}, *own)
    assert changes == [], (changes, log)
    # Without attributes to tell them apart, every group could be Keycloak's.
    changes, log = cleanup({"ad": server("here", attributes="")}, group("gone", day(90)), *own)
    assert changes == [] and "brings no attributes along" in log, (changes, log)


def check_changes_nothing_when_a_server_cannot_be_read():
    gone = group("gone", day(90)), group("here", day(90))
    for bad in (server("here", answers=False), server("here", failed=1), server(), server("here", added=5)):
        for servers in ({"bad": bad}, {"good": server("here"), "bad": bad}):
            changes, log = cleanup(servers, *gone)
            assert changes == [] and "changed nothing" in log, (servers, changes, log)


def check_a_group_of_any_server_is_not_gone():
    servers = {"ad": server("a"), "ldap": server("b", attributes="cn,entryDN")}
    b, c = (group(n, day(30), cn=[n], entryDN=[n]) for n in "bc")
    changes, log = cleanup(servers, group("a"), b, c)
    assert changes == ["update groups/0-b -d attributes.missing-since", "delete groups/0-c"], (changes, log)


def check_failures_are_in_the_log():
    # The CronJob shows only that a run failed.
    for refuse, step in (("credentials", "log in as client setup"), ("components/mapper-ad", "read the group mapper")):
        changes, log = cleanup({"ad": server("here")}, group("gone", day(30)), refuse=refuse, status=1)
        assert changes == [] and f'FAILED: step "{step}' in log and "403" in log, (refuse, changes, log)
    # One group that Keycloak does not let it change does not keep the others.
    changes, log = cleanup({"ad": server("here")}, group("a", day(30)), group("b", day(30)),
                           refuse="groups/0-a", status=1)
    assert changes == ["delete groups/0-b"] and "failed to delete group \"a\"" in log and "FAILED" in log, (changes, log)


if __name__ == "__main__":
    SCRIPTS = cleanup_scripts(render_otterscale())
    run([check_runs_once_a_day_and_never_twice_at_a_time, check_switches_turn_it_off,
         check_uses_the_setup_jobs_image_and_client_but_not_the_admin, check_name_fits_a_cronjob,
         check_marks_then_deletes_a_group_that_is_gone, check_leaves_keycloaks_own_groups_alone,
         check_changes_nothing_when_a_server_cannot_be_read, check_a_group_of_any_server_is_not_gone,
         check_failures_are_in_the_log])
