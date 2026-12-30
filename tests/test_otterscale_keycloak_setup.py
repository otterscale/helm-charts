import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(__file__))

from fake_kcadm import HANG_SECONDS  # noqa: E402
from keycloak_script import MAPPER_TYPES, PLUGIN, http_answers, realm_state, run_script, serverinfo  # noqa: E402
from render import (  # noqa: E402
    container, find, keycloak_client, keycloak_realm, render, render_otterscale, run, template,
    OTTERSCALE_CHART as CHART, OTTERSCALE_DASHBOARD_CLIENT as DASHBOARD, OTTERSCALE_HARBOR_CLIENT as HARBOR,
    OTTERSCALE_NAMESPACE as NS, OTTERSCALE_RELEASE as RELEASE, OTTERSCALE_REQUIRED as REQUIRED,
)

KEYCLOAK_SETUP = f"{RELEASE}-keycloak-setup"
KEYCLOAK_SETUP_CLIENT = "otterscale-keycloak-setup"
KEYCLOAK_SETUP_CLIENT_SECRET = f"{RELEASE}-keycloak-setup-client-secret"
KEYCLOAK_SETUP_SECRET_KEY = "client-secret"
KEYCLOAK_SETUP_REALM_MANAGEMENT = "realm-management"
KEYCLOAK_SETUP_CLIENT_ROLES = ["manage-clients", "manage-realm", "manage-users"]
KEYCLOAK_SETUP_ADMIN_API_SCOPE = "kc-admin-api"
KEYCLOAK_SETUP_README = os.path.join(CHART, "README.md")
KEYCLOAK_SETUP_SCRIPT = os.path.join(CHART, "files", "keycloak-setup.sh")
KEYCLOAK_SETUP_COMMON = os.path.join(CHART, "files", "keycloak-common.sh")
KEYCLOAK_SETUP_STEPS_BEGIN = "<!-- keycloak-setup-manual-steps:begin -->"
KEYCLOAK_SETUP_STEPS_END = "<!-- keycloak-setup-manual-steps:end -->"


def check_job_runs_on_install_and_upgrade():
    job = find(render_otterscale(), "Job", KEYCLOAK_SETUP)
    hooks = job["metadata"]["annotations"]["helm.sh/hook"].split(",")
    assert sorted(hooks) == ["post-install", "post-upgrade"], hooks


def keycloak_setup_plan(docs):
    text = keycloak_setup_mounted(docs, "KEYCLOAK_SETUP_PLAN")
    settings = []
    for line in text.splitlines():
        fields = line.split("\t")
        if fields[0] == "mapper":
            settings.append(tuple(fields[:5]) + (dict(f.split("=", 1) for f in fields[5:]),))
        else:
            settings.append(tuple(fields))
    return settings


def keycloak_setup_realm_mapper(docs, client_id, name):
    client = keycloak_client(keycloak_realm(docs, RELEASE), client_id)
    return [m for m in client["protocolMappers"] if m["name"] == name][0]


def keycloak_setup_absent(docs):
    names = [(d["kind"], d["metadata"]["name"]) for d in docs]
    return ("Job", KEYCLOAK_SETUP) not in names and ("ConfigMap", KEYCLOAK_SETUP) not in names


def check_switch_turns_the_job_off():
    assert keycloak_setup_absent(render_otterscale("--set", "keycloakSetup.enabled=false"))


def check_no_job_without_keycloak():
    assert keycloak_setup_absent(render_otterscale("--set", "keycloak.enabled=false"))


KEYCLOAK_SETUP_NO_GROUPS_MAPPER = ("no-mapper", HARBOR, "groups-mapper", "oidc-group-membership-mapper")


def check_plan_is_the_realm_settings():
    d = render_otterscale()
    plan = keycloak_setup_plan(d)
    assert [s[:3] for s in plan] == [
        ("group-role", "harbor_admin", DASHBOARD),
        ("mapper", DASHBOARD, "roles-mapper"),
        ("mapper", DASHBOARD, "harbor-roles-mapper"),
        ("mapper", HARBOR, "harbor-roles-mapper"),
        ("admin-api-scope", DASHBOARD),
        ("admin-api-scope", KEYCLOAK_SETUP_CLIENT),
        ("other-mappers", DASHBOARD, "groups"),
        ("other-mappers", HARBOR, "groups"),
        ("plugin", PLUGIN),
        ("mapper", DASHBOARD, "group-claim-mapper"),
        ("mapper", HARBOR, "group-claim-mapper"),
        KEYCLOAK_SETUP_NO_GROUPS_MAPPER[:3],
    ], plan
    assert plan[-1] == KEYCLOAK_SETUP_NO_GROUPS_MAPPER, plan[-1]
    for setting, older in zip(plan[6:8], ([], [",".join(KEYCLOAK_SETUP_NO_GROUPS_MAPPER[2:])])):
        assert sorted(setting[3:]) == sorted([
            f"group-claim-mapper,{PLUGIN}", "harbor-roles-mapper,oidc-usermodel-client-role-mapper", *older]), setting
    for setting in plan[9:11]:
        assert setting[3:5] == ("openid-connect", PLUGIN), setting
        assert setting[5] == keycloak_setup_realm_mapper(d, setting[1], setting[2])["config"], setting
    assert plan[0] == ("group-role", "harbor_admin", DASHBOARD, "harbor_admin"), plan[0]
    for setting in plan[1:4]:
        mapper = keycloak_setup_realm_mapper(d, setting[1], setting[2])
        assert setting[3:5] == ("openid-connect", "oidc-usermodel-client-role-mapper"), setting
        assert setting[5] == mapper["config"], (setting, mapper)
        assert setting[5]["usermodel.clientRoleMapping.clientId"] == DASHBOARD, setting


def check_plan_follows_the_dashboard_client():
    plan = keycloak_setup_plan(render_otterscale("--set", "keycloakRealm.clients.dashboard.id=hub"))
    assert [s[:3] for s in plan] == [
        ("group-role", "harbor_admin", "hub"),
        ("mapper", "hub", "roles-mapper"),
        ("mapper", "hub", "harbor-roles-mapper"),
        ("mapper", HARBOR, "harbor-roles-mapper"),
        ("admin-api-scope", "hub"),
        ("admin-api-scope", KEYCLOAK_SETUP_CLIENT),
        ("other-mappers", "hub", "groups"),
        ("other-mappers", HARBOR, "groups"),
        ("plugin", PLUGIN),
        ("mapper", "hub", "group-claim-mapper"),
        ("mapper", HARBOR, "group-claim-mapper"),
        KEYCLOAK_SETUP_NO_GROUPS_MAPPER[:3],
    ], plan
    assert plan[1][5]["claim.name"] == "resource_access.hub.roles", plan[1]
    for setting in plan[1:4]:
        assert setting[5]["usermodel.clientRoleMapping.clientId"] == "hub", setting
    for setting in plan[9:11]:
        assert setting[5]["role.client"] == "hub", setting
    assert DASHBOARD not in json.dumps(plan), plan


def check_plan_follows_the_admin_group():
    plan = keycloak_setup_plan(render_otterscale("--set", "harborOIDC.adminGroup=registry-admins"))
    assert [s for s in plan if s[0] == "group-role"] == [
        ("group-role", "registry-admins", DASHBOARD, "registry-admins")], plan


def check_plan_without_harbor_has_no_harbor_settings():
    plan = keycloak_setup_plan(render_otterscale("--set", "harbor.enabled=false"))
    assert [s[:3] for s in plan] == [
        ("mapper", DASHBOARD, "roles-mapper"),
        ("admin-api-scope", DASHBOARD),
        ("admin-api-scope", KEYCLOAK_SETUP_CLIENT),
        ("other-mappers", DASHBOARD, "groups"),
        ("plugin", PLUGIN),
        ("mapper", DASHBOARD, "group-claim-mapper"),
    ], plan
    assert plan[3][3:] == (f"group-claim-mapper,{PLUGIN}",), plan[3]


def check_plan_gives_the_admin_api_scope_where_the_realm_does():
    d = render_otterscale()
    realm = keycloak_realm(d, RELEASE)
    want = [c["clientId"] for c in realm["clients"]
            if KEYCLOAK_SETUP_ADMIN_API_SCOPE in c.get("defaultClientScopes", [])]
    got = [s[1] for s in keycloak_setup_plan(d) if s[0] == "admin-api-scope"]
    assert DASHBOARD in want, want
    assert got == want, (got, want)


def check_nobody_gets_a_role_that_reads_every_client():
    d = render_otterscale()
    realm = keycloak_realm(d, RELEASE)
    roles = {u["username"]: u.get("clientRoles", {}).get(KEYCLOAK_SETUP_REALM_MANAGEMENT) for u in realm["users"]}
    assert roles.pop(f"service-account-{KEYCLOAK_SETUP_CLIENT}") == KEYCLOAK_SETUP_CLIENT_ROLES, roles
    assert roles == {"admin": None, f"service-account-{DASHBOARD}": ["view-users"]}, roles
    assert not [r for r in realm["roles"]["client"][DASHBOARD] if r["composite"]], realm["roles"]


def check_realm_that_does_not_parse_fails_the_render():
    r = template(RELEASE, CHART, NS, *REQUIRED, "--set-string", 'keycloakRealm.clients.dashboard.secret=ab"cd')
    assert r.returncode != 0 and "is not valid JSON" in r.stderr, r.stderr[:300]
    assert "keycloak-realm.json" in r.stderr, r.stderr[:300]
    with tempfile.TemporaryDirectory() as tmp:
        chart = shutil.copytree(CHART, os.path.join(tmp, "otterscale"))
        realm_file = os.path.join(chart, "files", "keycloak-realm.json")
        with open(realm_file) as f:
            text = f.read()
        assert '"realm": "otterscale",' in text
        with open(realm_file, "w") as f:
            f.write(text.replace('"realm": "otterscale",', "", 1))
        r = template(RELEASE, chart, NS, *REQUIRED)
        assert r.returncode != 0 and 'has no "realm"' in r.stderr, r.stderr[:300]


def keycloak_setup_container(docs, job=KEYCLOAK_SETUP):
    return container(find(docs, "Job", job)["spec"]["template"]["spec"], "keycloak-setup")


def keycloak_setup_env(docs, job=KEYCLOAK_SETUP):
    return {e["name"]: e for e in keycloak_setup_container(docs, job)["env"]}


def keycloak_setup_keycloak_container(docs):
    return container(find(docs, "StatefulSet", f"{RELEASE}-keycloak")["spec"]["template"]["spec"], "keycloak")


def check_default_keycloak_makes_the_admin_api_scope():
    # Keycloak makes the kc-admin-api client scope in every realm from 26.8.2
    # on ("Migrating to 26.8.2" in its upgrading guide).
    d = render_otterscale()
    job, keycloak = keycloak_setup_container(d)["image"], keycloak_setup_keycloak_container(d)["image"]
    assert job == keycloak, (job, keycloak)
    repository, tag = job.rsplit(":", 1)
    assert repository == "quay.io/keycloak/keycloak", job
    assert tuple(int(n) for n in tag.split(".")) >= (26, 8, 2), tag


def check_job_uses_keycloaks_image_service_and_admin():
    d = render_otterscale("--set", "keycloak.image.tag=26.9.0")
    c = keycloak_setup_container(d)
    keycloak = keycloak_setup_keycloak_container(d)
    assert c["image"] == keycloak["image"] == "quay.io/keycloak/keycloak:26.9.0", (c["image"], keycloak["image"])
    env = keycloak_setup_env(d)
    service = find(d, "Service", f"{RELEASE}-keycloak-http")
    assert 80 in [p["port"] for p in service["spec"]["ports"]], service["spec"]["ports"]
    assert env["KEYCLOAK_URL"]["value"] == f"http://{RELEASE}-keycloak-http:80/auth", env["KEYCLOAK_URL"]
    assert env["KEYCLOAK_REALM"]["value"] == "otterscale", env["KEYCLOAK_REALM"]
    secret = env["KC_CLI_PASSWORD"]["valueFrom"]["secretKeyRef"]
    assert "value" not in env["KC_CLI_PASSWORD"], env["KC_CLI_PASSWORD"]
    assert secret == {"name": f"{RELEASE}-keycloak-admin", "key": "KC_BOOTSTRAP_ADMIN_PASSWORD"}, secret
    assert env["KEYCLOAK_ADMIN_SECRET"]["value"] == secret["name"], env["KEYCLOAK_ADMIN_SECRET"]
    user = env["KEYCLOAK_ADMIN_USER"]["valueFrom"]["configMapKeyRef"]
    assert user == {"name": f"{RELEASE}-keycloak-env", "key": "KC_BOOTSTRAP_ADMIN_USERNAME"}, user
    sources = [s.get("secretRef", s.get("configMapRef"))["name"] for s in keycloak["envFrom"]]
    assert secret["name"] in sources and user["name"] in sources, sources
    assert "KC_BOOTSTRAP_ADMIN_PASSWORD" in find(d, "Secret", secret["name"])["data"]
    assert find(d, "ConfigMap", user["name"])["data"]["KC_BOOTSTRAP_ADMIN_USERNAME"] == "admin"


def check_job_image_follows_keycloaks_digest():
    digest = "sha256:" + "0123456789abcdef" * 4
    d = render_otterscale("--set", f"keycloak.image.digest={digest}")
    keycloak = container(find(d, "StatefulSet", f"{RELEASE}-keycloak")["spec"]["template"]["spec"], "keycloak")
    image = keycloak_setup_container(d)["image"]
    assert image == keycloak["image"] == f"quay.io/keycloak/keycloak@{digest}", (image, keycloak["image"])


def check_job_url_follows_keycloaks_path_and_port():
    d = render_otterscale("--set", "keycloak.http.relativePath=/sso/", "--set", "keycloak.service.httpPort=8080")
    service = find(d, "Service", f"{RELEASE}-keycloak-http")
    assert 8080 in [p["port"] for p in service["spec"]["ports"]], service["spec"]["ports"]
    url = keycloak_setup_env(d)["KEYCLOAK_URL"]
    assert url["value"] == f"http://{RELEASE}-keycloak-http:8080/sso", url


def check_failure_names_the_log_to_read():
    for release, ns in ((RELEASE, NS), ("hub", "hub-system")):
        job = f"{release}-keycloak-setup"
        command = keycloak_setup_env(render(release, CHART, ns, *REQUIRED), job)["KEYCLOAK_SETUP_LOG_COMMAND"]
        assert command["value"] == f"kubectl -n {ns} logs job/{job}", command


def check_wait_seconds_is_a_positive_whole_number():
    for bad in ("10m", "0", "-5", "1.5", ""):
        r = template(RELEASE, CHART, NS, *REQUIRED, "--set", f"keycloakSetup.waitSeconds={bad}")
        assert r.returncode != 0 and "keycloakSetup.waitSeconds" in r.stderr, (bad, r.stderr[:300])
    render_otterscale("--set", "keycloakSetup.waitSeconds=10m", "--set", "keycloakSetup.enabled=false")
    d = render_otterscale("--set", "keycloakSetup.waitSeconds=900")
    assert keycloak_setup_env(d)["KEYCLOAK_WAIT_SECONDS"]["value"] == "900"
    assert find(d, "Job", KEYCLOAK_SETUP)["spec"]["activeDeadlineSeconds"] == 1200


def keycloak_setup_mounted_file(docs, path):
    pod = find(docs, "Job", KEYCLOAK_SETUP)["spec"]["template"]["spec"]
    mounts = {m["name"]: m["mountPath"] for m in keycloak_setup_container(docs)["volumeMounts"]}
    volume = [v["name"] for v in pod["volumes"] if v.get("configMap", {}).get("name") == KEYCLOAK_SETUP]
    assert len(volume) == 1, pod["volumes"]
    directory, key = os.path.split(path)
    assert directory == mounts[volume[0]], (path, mounts)
    data = find(docs, "ConfigMap", KEYCLOAK_SETUP)["data"]
    assert key in data, (path, sorted(data))
    return data[key]


def keycloak_setup_mounted(docs, env_name):
    return keycloak_setup_mounted_file(docs, keycloak_setup_env(docs)[env_name]["value"])


def keycloak_setup_script(docs):
    command = keycloak_setup_container(docs)["command"]
    assert command[:-1] == ["/bin/bash"], command
    return keycloak_setup_mounted_file(docs, command[-1])


def check_job_runs_the_chart_script():
    with open(KEYCLOAK_SETUP_SCRIPT) as f:
        script = f.read()
    assert script.strip(), f"{KEYCLOAK_SETUP_SCRIPT} is empty"
    d = render_otterscale()
    assert keycloak_setup_script(d) == script, "the Job's script is not files/keycloak-setup.sh"
    with open(KEYCLOAK_SETUP_COMMON) as f:
        common = f.read()
    folder = os.path.dirname(keycloak_setup_container(d)["command"][-1])
    assert common.strip() and keycloak_setup_mounted_file(d, f"{folder}/common.sh") == common, folder


def check_script_parses():
    assert shutil.which("bash"), "bash is needed to check the syntax of the Job's script"
    d = render_otterscale()
    folder = os.path.dirname(keycloak_setup_container(d)["command"][-1])
    for script in (keycloak_setup_script(d), keycloak_setup_mounted_file(d, f"{folder}/common.sh")):
        r = subprocess.run(["bash", "-n"], input=script, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def check_job_lifecycle():
    wait = 900
    d = render_otterscale("--set", f"keycloakSetup.waitSeconds={wait}")
    job = find(d, "Job", KEYCLOAK_SETUP)
    annotations = job["metadata"]["annotations"]
    assert annotations["helm.sh/hook-delete-policy"] == "before-hook-creation", annotations
    assert job["spec"]["backoffLimit"] == 0, job["spec"]["backoffLimit"]
    pod = job["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "Never", pod["restartPolicy"]
    waits = keycloak_setup_env(d)["KEYCLOAK_WAIT_SECONDS"]
    assert waits["value"] == str(wait), waits
    deadline = job["spec"]["activeDeadlineSeconds"]
    assert deadline > wait, deadline
    assert keycloak_setup_env(d)["KEYCLOAK_DEADLINE_SECONDS"]["value"] == str(deadline), deadline
    c = keycloak_setup_container(d)
    assert c["securityContext"]["readOnlyRootFilesystem"] is True, c["securityContext"]
    tmp = [m["name"] for m in c["volumeMounts"] if m["mountPath"] == "/tmp"]
    assert len(tmp) == 1, c["volumeMounts"]
    volumes = [v for v in pod["volumes"] if v["name"] == tmp[0]]
    assert len(volumes) == 1 and "emptyDir" in volumes[0], pod["volumes"]


def check_realm_has_the_setup_client():
    d = render_otterscale()
    realm = keycloak_realm(d, RELEASE)
    client = keycloak_client(realm, KEYCLOAK_SETUP_CLIENT)
    assert client["serviceAccountsEnabled"] is True, client
    assert client["publicClient"] is False, client
    for flow in ("standardFlowEnabled", "implicitFlowEnabled", "directAccessGrantsEnabled"):
        assert client[flow] is False, (flow, client)
    assert client["defaultClientScopes"] == [KEYCLOAK_SETUP_ADMIN_API_SCOPE], client
    secret = find(d, "Secret", KEYCLOAK_SETUP_CLIENT_SECRET)["stringData"][KEYCLOAK_SETUP_SECRET_KEY]
    assert len(secret) == 32 and client["secret"] == secret, (client["secret"], secret)
    users = [u for u in realm["users"] if u.get("serviceAccountClientId") == KEYCLOAK_SETUP_CLIENT]
    assert len(users) == 1, users
    assert users[0]["username"] == f"service-account-{KEYCLOAK_SETUP_CLIENT}", users
    assert users[0]["clientRoles"] == {KEYCLOAK_SETUP_REALM_MANAGEMENT: KEYCLOAK_SETUP_CLIENT_ROLES}, users


def check_setup_client_secret_outlives_its_release():
    secret = find(render_otterscale(), "Secret", KEYCLOAK_SETUP_CLIENT_SECRET)
    assert secret["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep", secret["metadata"]


def check_no_setup_client_without_the_job():
    d = render_otterscale("--set", "keycloakSetup.enabled=false")
    clients = [c["clientId"] for c in keycloak_realm(d, RELEASE)["clients"]]
    assert KEYCLOAK_SETUP_CLIENT not in clients, clients
    users = [u.get("serviceAccountClientId") for u in keycloak_realm(d, RELEASE)["users"]]
    assert KEYCLOAK_SETUP_CLIENT not in users, users
    assert ("Secret", KEYCLOAK_SETUP_CLIENT_SECRET) not in [(x["kind"], x["metadata"]["name"]) for x in d]


def check_job_gets_the_client_secret():
    env = keycloak_setup_env(render_otterscale())
    assert "value" not in env["KC_CLI_CLIENT_SECRET"], env["KC_CLI_CLIENT_SECRET"]
    ref = env["KC_CLI_CLIENT_SECRET"]["valueFrom"]["secretKeyRef"]
    assert ref == {"name": KEYCLOAK_SETUP_CLIENT_SECRET, "key": KEYCLOAK_SETUP_SECRET_KEY}, ref
    assert env["KEYCLOAK_SETUP_CLIENT"]["value"] == KEYCLOAK_SETUP_CLIENT, env["KEYCLOAK_SETUP_CLIENT"]
    assert env["KEYCLOAK_SETUP_CLIENT_SECRET_NAME"]["value"] == KEYCLOAK_SETUP_CLIENT_SECRET
    assert env["KEYCLOAK_SETUP_CLIENT_ROLES"]["value"].split() == KEYCLOAK_SETUP_CLIENT_ROLES
    assert env["KEYCLOAK_REALM_MANAGEMENT"]["value"] == KEYCLOAK_SETUP_REALM_MANAGEMENT
    assert env["KEYCLOAK_ADMIN_API_SCOPE"]["value"] == KEYCLOAK_SETUP_ADMIN_API_SCOPE


def check_job_makes_the_client_the_realm_has():
    d = render_otterscale()
    made = json.loads(keycloak_setup_mounted(d, "KEYCLOAK_SETUP_CLIENT_FILE"))
    seeded = keycloak_client(keycloak_realm(d, RELEASE), KEYCLOAK_SETUP_CLIENT)
    assert "secret" not in made, made
    assert made == {k: v for k, v in seeded.items() if k != "secret"}, (made, seeded)


def keycloak_setup_readme_steps():
    with open(KEYCLOAK_SETUP_README) as f:
        text = f.read()
    for marker in (KEYCLOAK_SETUP_STEPS_BEGIN, KEYCLOAK_SETUP_STEPS_END):
        assert text.count(marker) == 1, f"want {marker} once in README.md"
    return text.split(KEYCLOAK_SETUP_STEPS_BEGIN)[1].split(KEYCLOAK_SETUP_STEPS_END)[0].strip("\n")


def check_job_prints_the_readme_steps():
    d = render_otterscale()
    printed = keycloak_setup_mounted(d, "KEYCLOAK_SETUP_MANUAL_STEPS")
    assert printed.strip("\n") == keycloak_setup_readme_steps(), printed
    source = keycloak_setup_env(d)["KEYCLOAK_SETUP_MANUAL_STEPS_SOURCE"]["value"]
    assert source == "README.md#making-the-setup-client-by-hand", source


def check_job_names_what_the_steps_placeholders_stand_for():
    for release, keycloak in ((RELEASE, f"{RELEASE}-keycloak"), ("keycloak-hub", "keycloak-hub")):
        d = render(release, CHART, NS, *REQUIRED)
        env = {k: v.get("value") for k, v in keycloak_setup_env(d, f"{keycloak}-setup").items()}
        find(d, "StatefulSet", keycloak)
        assert env["KEYCLOAK_SETUP_KEYCLOAK"] == keycloak, env
        assert env["KEYCLOAK_SETUP_CLIENT_SECRET_NAME"] == f"{keycloak}-setup-client-secret", env
        find(d, "Secret", env["KEYCLOAK_SETUP_CLIENT_SECRET_NAME"])
        assert (env["KEYCLOAK_SETUP_RELEASE"], env["KEYCLOAK_SETUP_NAMESPACE"]) == (release, NS), env
        assert env["KEYCLOAK_CONSOLE_URL"] == "https://otterscale.example.com/auth/admin/", env


def check_readme_steps_make_the_client_the_chart_expects():
    steps = keycloak_setup_readme_steps()
    for word in [KEYCLOAK_SETUP_CLIENT, KEYCLOAK_SETUP_ADMIN_API_SCOPE, "<keycloak>-setup-client-secret",
                 KEYCLOAK_SETUP_SECRET_KEY, KEYCLOAK_SETUP_REALM_MANAGEMENT, *KEYCLOAK_SETUP_CLIENT_ROLES]:
        assert word in steps, word


def keycloak_setup_run(state, *statuses, docs=None, **env):
    docs = docs or DOCS
    pod = find(docs, "Job", KEYCLOAK_SETUP)["spec"]["template"]["spec"]
    with http_answers(*statuses or [200]) as url:
        status, log, changes, state = run_script(
            docs, pod, "keycloak-setup", state, **{"KEYCLOAK_URL": url, "KEYCLOAK_WAIT_SECONDS": "0", **env})
    return status, [line.replace("keycloak-setup: ", "", 1) for line in log.splitlines()], changes, state


def keycloak_setup_older_realm():
    state = realm_state(DOCS, RELEASE)
    setup, dashboard = f"clients/id-{KEYCLOAK_SETUP_CLIENT}", f"clients/id-{DASHBOARD}"
    state["clients"] = [c for c in state["clients"] if c["clientId"] != KEYCLOAK_SETUP_CLIENT]
    for path in [p for p in state if p.startswith((setup, f"users/id-service-account-{KEYCLOAK_SETUP_CLIENT}"))]:
        del state[path]
    mappers = {m["name"]: m for m in state[f"{dashboard}/protocol-mappers/models"]}
    del mappers["harbor-roles-mapper"], mappers["group-claim-mapper"]
    del mappers["roles-mapper"]["config"]["usermodel.clientRoleMapping.clientId"]
    state[f"{dashboard}/protocol-mappers/models"] = list(mappers.values())
    state[f"clients/id-{HARBOR}/protocol-mappers/models"] = [
        {"id": "id-groups-mapper", "name": "groups-mapper", "protocol": "openid-connect",
         "protocolMapper": "oidc-group-membership-mapper", "consentRequired": False,
         "config": {"claim.name": "groups"}}]
    scope = {"id": f"id-{KEYCLOAK_SETUP_ADMIN_API_SCOPE}", "name": KEYCLOAK_SETUP_ADMIN_API_SCOPE}
    state[f"{dashboard}/default-client-scopes"].remove(scope)
    state[f"{dashboard}/optional-client-scopes"].append(scope)
    state[f"{dashboard}/roles"] = [r for r in state[f"{dashboard}/roles"] if r["name"] == "admin"]
    state[f"groups/id-harbor_admin/role-mappings/clients/id-{DASHBOARD}"] = []
    return state


def keycloak_setup_sorted(state):
    return {path: sorted(v, key=lambda i: str(i.get("id"))) if isinstance(v, list) else v
            for path, v in state.items() if v != []}


def check_script_sets_up_a_new_realm_once():
    status, log, changes, realm = NEW
    # A real Keycloak 26.8.2 gives the same log. Check there again after a
    # change to this list.
    assert status == 0 and log[1:] == [
        "logged in as client otterscale-keycloak-setup",
        "group /harbor_admin: already holds role harbor_admin of client otterscale-dashboard",
        "client otterscale-dashboard: mapper roles-mapper is already set",
        "client otterscale-dashboard: mapper harbor-roles-mapper is already set",
        "client otterscale-harbor: mapper harbor-roles-mapper is already set",
        "client otterscale-dashboard: already has default client scope kc-admin-api",
        "client otterscale-keycloak-setup: already has default client scope kc-admin-api",
        "Keycloak has plugin otterscale-group-claim-mapper",
        "client otterscale-dashboard: mapper group-claim-mapper is already set",
        "client otterscale-harbor: mapper group-claim-mapper is already set",
        "client otterscale-harbor: already has no mapper groups-mapper",
        "done: realm otterscale has every setting",
    ], (status, log)
    assert changes == [] and realm == realm_state(DOCS, RELEASE), changes


def check_script_waits_for_keycloak_and_tries_again():
    status, log, _, realm = keycloak_setup_run(realm_state(DOCS, RELEASE), 503, 503, 200, KEYCLOAK_WAIT_SECONDS="60")
    assert status == 0 and realm == REALM and not [line for line in log if line.startswith("attempt ")], log
    request = f"get clients/id-{DASHBOARD}/roles"
    status, log, _, realm = keycloak_setup_run(
        realm_state(DOCS, RELEASE), REFUSE_ONCE=request, KEYCLOAK_WAIT_SECONDS="60")
    assert status == 0 and realm == REALM, log
    assert len([line for line in log if line.startswith("attempt 1 failed: ") and "403" in line]) == 1, log
    status, log, _, _ = keycloak_setup_run(
        realm_state(DOCS, RELEASE), 200, 503, REFUSE_ONCE="get serverinfo", KEYCLOAK_WAIT_SECONDS="8")
    assert status == 1 and "HTTP 503, not 200" in log[-1], log


def check_script_brings_an_older_realm_to_the_same_settings():
    status, log, changes, realm = keycloak_setup_run(keycloak_setup_older_realm())
    assert status == 0 and log[-1] == "done: realm otterscale has every setting", log
    setup, dashboard, harbor = (f"clients/id-{c}" for c in (KEYCLOAK_SETUP_CLIENT, DASHBOARD, HARBOR))
    client = f"--cclientid {KEYCLOAK_SETUP_REALM_MANAGEMENT} --rolename"
    made = [c.split(" -s ")[0] for c in changes]
    assert made == [
        "create clients",
        f"update {setup}",
        f"add-roles --uid id-service-account-{KEYCLOAK_SETUP_CLIENT} {client} "
        + " --rolename ".join(KEYCLOAK_SETUP_CLIENT_ROLES),
        f"create {dashboard}/roles",
        f"add-roles --gid id-harbor_admin --cclientid {DASHBOARD} --rolename harbor_admin",
        f"update {dashboard}/protocol-mappers/models/id-roles-mapper",
        f"create {dashboard}/protocol-mappers/models",
        f"create {harbor}/protocol-mappers/models",
        f"delete {dashboard}/optional-client-scopes/id-{KEYCLOAK_SETUP_ADMIN_API_SCOPE}",
        f"update {dashboard}/default-client-scopes/id-{KEYCLOAK_SETUP_ADMIN_API_SCOPE}",
        f"create {dashboard}/protocol-mappers/models",
        f"create {harbor}/protocol-mappers/models",
        f"delete {harbor}/protocol-mappers/models/id-groups-mapper",
    ], changes
    assert keycloak_setup_sorted(realm) == keycloak_setup_sorted(REALM), realm


def keycloak_setup_claim(state, client):
    group, roles = "id-harbor_admin", f"groups/id-harbor_admin/role-mappings/clients/id-{DASHBOARD}"
    roles, claim = [r["name"] for r in state[roles]], []
    for mapper in state[f"clients/id-{client}/protocol-mappers/models"]:
        if mapper["config"].get("claim.name") == "groups":
            claim += {"oidc-group-membership-mapper": ["harbor_admin"], PLUGIN: [group],
                      "oidc-usermodel-client-role-mapper": roles}[mapper["protocolMapper"]]
    return claim


def check_script_keeps_harbors_admins_wherever_it_stops():
    plan = keycloak_setup_mounted(DOCS, "KEYCLOAK_SETUP_PLAN").splitlines(keepends=True)
    seen = set()
    for steps in range(len(plan) + 1):
        docs = copy.deepcopy(DOCS)
        find(docs, "ConfigMap", KEYCLOAK_SETUP)["data"]["plan.tsv"] = "".join(plan[:steps])
        status, log, _, stopped = keycloak_setup_run(keycloak_setup_older_realm(), docs=docs)
        claim = keycloak_setup_claim(stopped, HARBOR)
        assert status == 0 and "harbor_admin" in claim, (steps, claim, log)
        seen.add(tuple(claim))
        status, log, _, realm = keycloak_setup_run(stopped)
        assert status == 0 and keycloak_setup_sorted(realm) == keycloak_setup_sorted(REALM), (steps, log)
    assert seen == {("harbor_admin",), ("harbor_admin", "harbor_admin"),
                    ("harbor_admin", "harbor_admin", "id-harbor_admin"), ("harbor_admin", "id-harbor_admin")}, seen


def check_script_stops_without_the_plugin():
    realm = keycloak_setup_older_realm()
    realm["serverinfo"] = [serverinfo(*(t for t in MAPPER_TYPES if t != PLUGIN))]
    realm[f"clients/id-{DASHBOARD}/protocol-mappers/models"].append({
        "id": "id-own", "name": "own groups", "protocolMapper": "oidc-group-membership-mapper",
        "config": {"claim.name": "groups"}})
    status, log, changes, realm = keycloak_setup_run(realm)
    left = [line.split(":")[1].split(" alone")[0] for line in log if "left mapper" in line]
    assert left == [' left mapper "own groups"'], log
    assert status == 1 and log[-1].startswith(f'FAILED: step "find plugin {PLUGIN} in Keycloak" failed: '), log
    for word in ("nobody has the access given to a group by its ID", "With Harbor, its admins keep their role", f"{PLUGIN}.jar",
                 f"kubectl -n {NS} rollout status statefulset {RELEASE}-keycloak --timeout=1m",
                 "Correct keycloak.extraInitContainers or keycloak.extraVolumeMounts",
                 f"kubectl -n {NS} exec {RELEASE}-keycloak-0 -c keycloak -- ls -l /opt/keycloak/providers",
                 "ghcr.io/otterscale/keycloakify, 1.3.0", keycloak_setup_env(DOCS)["KEYCLOAK_LOG_COMMAND"]["value"]):
        assert word in log[-1], (word, log[-1])
    assert keycloak_setup_claim(realm, HARBOR) == ["harbor_admin", "harbor_admin"], realm
    assert not [c for c in changes if "group-claim-mapper" in c or "groups-mapper" in c], changes
    status, log, changes, _ = keycloak_setup_run({**REALM, "serverinfo": realm["serverinfo"]})
    assert status == 1 and changes == [] and "Keycloak runs without it" in log[-1], (log, changes)


def check_script_waits_for_the_keycloak_that_has_the_plugin():
    older = serverinfo("oidc-usermodel-client-role-mapper")
    realm = {**keycloak_setup_older_realm(), "serverinfo": [older, older, serverinfo(*MAPPER_TYPES)]}
    status, log, _, realm = keycloak_setup_run(realm, KEYCLOAK_WAIT_SECONDS="60")
    assert status == 0 and keycloak_setup_sorted(realm) == keycloak_setup_sorted(REALM), log
    assert len([line for line in log if f"Keycloak has no plugin {PLUGIN}; looking again" in line]) == 1, log


def check_script_waits_for_the_keycloak_that_makes_the_admin_api_scope():
    realm = copy.deepcopy(REALM)
    realm[f"clients/id-{KEYCLOAK_SETUP_CLIENT}/default-client-scopes"] = []
    older = [s for s in realm["client-scopes"] if s["name"] != KEYCLOAK_SETUP_ADMIN_API_SCOPE]
    status, log, _, waited = keycloak_setup_run(
        {**realm, "older client-scopes": [older] * 5}, KEYCLOAK_WAIT_SECONDS="60")
    assert status == 0 and keycloak_setup_sorted(waited) == keycloak_setup_sorted(REALM), log
    assert not [line for line in log if line.startswith("attempt ")], log
    says = f"Keycloak has no client scope {KEYCLOAK_SETUP_ADMIN_API_SCOPE}; looking again"
    assert len([line for line in log if says in line]) == 1, log

    status, log, _, _ = keycloak_setup_run({**realm, "client-scopes": older})
    assert status == 1 and log[-1].startswith(
        f'FAILED: step "find client scope {KEYCLOAK_SETUP_ADMIN_API_SCOPE}" failed: realm otterscale has none'), log
    for word in ("26.8.2", f"kubectl -n {NS} rollout status statefulset {RELEASE}-keycloak --timeout=1m",
                 keycloak_setup_env(DOCS)["KEYCLOAK_LOG_COMMAND"]["value"], "keycloak.image.tag"):
        assert word in log[-1], (word, log[-1])


def check_script_tries_until_the_time_is_up_while_older_keycloaks_answer():
    stale = {**copy.deepcopy(REALM), "older groups": [[]] * 4}
    status, log, _, _ = keycloak_setup_run(stale, KEYCLOAK_WAIT_SECONDS="60")
    assert status == 1 and len([line for line in log if line.startswith("attempt ")]) == 2, log

    stale[f"clients/id-{KEYCLOAK_SETUP_CLIENT}/default-client-scopes"] = []
    older = [s for s in stale["client-scopes"] if s["name"] != KEYCLOAK_SETUP_ADMIN_API_SCOPE]
    status, log, _, realm = keycloak_setup_run(
        {**stale, "older client-scopes": [older]}, KEYCLOAK_WAIT_SECONDS="60")
    assert status == 0 and keycloak_setup_sorted(realm) == keycloak_setup_sorted(REALM), log
    assert len([line for line in log if line.startswith("attempt ")]) == 4, log

    lasting = copy.deepcopy(REALM)
    lasting["serverinfo"] = [serverinfo(*(t for t in MAPPER_TYPES if t != PLUGIN)), serverinfo(*MAPPER_TYPES)]
    for mapper in lasting[f"clients/id-{HARBOR}/protocol-mappers/models"]:
        if mapper["name"] == "group-claim-mapper":
            mapper["protocolMapper"] = "oidc-hardcoded-claim-mapper"
    status, log, _, _ = keycloak_setup_run(lasting, KEYCLOAK_WAIT_SECONDS="10", KEYCLOAK_DEADLINE_SECONDS="85")
    assert status == 1 and "it is not a otterscale-group-claim-mapper mapper" in log[-1], log
    assert len([line for line in log if line.startswith("attempt ")]) > 2, log


def check_script_puts_changed_mappers_back():
    realm = copy.deepcopy(REALM)
    for client in (DASHBOARD, HARBOR):
        for mapper in realm[f"clients/id-{client}/protocol-mappers/models"]:
            if mapper["name"] == "harbor-roles-mapper":
                mapper["config"].update({"claim.name": "harbor_roles", "userinfo.token.claim": "false"})
            if mapper["name"] == "group-claim-mapper":
                del mapper["config"]["excluded.group"]
    status, log, changes, realm = keycloak_setup_run(realm)
    assert status == 0 and [c.split(" -s ")[0] for c in changes] == [
        f"update clients/id-{client}/protocol-mappers/models/id-{name}"
        for name in ("harbor-roles-mapper", "group-claim-mapper") for client in (DASHBOARD, HARBOR)], (log, changes)
    assert realm == REALM, realm


def check_script_names_other_mappers_of_the_claim():
    realm = copy.deepcopy(REALM)
    names = {"protocolMapper": "oidc-group-membership-mapper", "config": {"claim.name": "groups"}}
    realm[f"clients/id-{DASHBOARD}/protocol-mappers/models"] += [
        {"id": "id-own", "name": "own groups", **names},
        {"id": "id-nested", "name": "nested", **names, "config": {"claim.name": "groups.all"}}]
    realm["client-scopes"] += [{"id": f"id-{s}", "name": s, "protocolMappers": [{"name": "of a scope", **names}]}
                               for s in ("team", "asked", "unused")]
    realm[f"clients/id-{HARBOR}/optional-client-scopes"].append({"id": "id-asked", "name": "asked"})
    realm[f"clients/id-{HARBOR}/default-client-scopes"].append({"id": "id-team", "name": "team"})
    status, log, changes, _ = keycloak_setup_run(realm)
    assert status == 0 and changes == [], (log, changes)
    says = "alone, which writes claim groups too. Remove it if it writes names of groups: "
    assert [line.split(says)[0] for line in log if says in line] == [
        f'client {DASHBOARD}: left mapper "own groups" ',
        f'client {HARBOR}: left mapper "of a scope" of its client scope "team" ',
        f'client {HARBOR}: left mapper "of a scope" of its client scope "asked" '], log


def check_script_makes_the_admin_group_when_the_realm_has_none():
    realm = json.loads(json.dumps(REALM))
    realm["groups"] = [g for g in realm["groups"] if g["name"] != "harbor_admin"]
    del realm[f"groups/id-harbor_admin/role-mappings/clients/id-{DASHBOARD}"]
    status, log, changes, realm = keycloak_setup_run(realm)
    assert status == 0 and changes == [
        "create groups -s name=harbor_admin",
        f"add-roles --gid id-harbor_admin --cclientid {DASHBOARD} --rolename harbor_admin",
    ], (log, changes)
    assert keycloak_setup_sorted(realm) == keycloak_setup_sorted(REALM), realm


def check_script_names_other_groups_named_like_the_admin_group():
    realm = copy.deepcopy(REALM)
    paths = ["/team/harbor_admin", "/a,b/inner/harbor_admin"]
    for above, path in zip(("team", "inner"), paths):
        realm[f"groups/id-{above}/children"] = [{"id": f"id-of-{above}", "name": "harbor_admin", "path": path}]
    status, log, changes, _ = keycloak_setup_run(realm)
    assert status == 0 and changes == [], (log, changes)
    says = f": left alone, since this job gives role harbor_admin of client {DASHBOARD} only to /harbor_admin. "
    assert [line.split(says)[0] for line in log if says in line] == [f"group {path}" for path in paths], log


def check_script_repairs_its_client_as_the_admin():
    roles = (f"users/id-service-account-{KEYCLOAK_SETUP_CLIENT}/role-mappings/clients/"
             f"id-{KEYCLOAK_SETUP_REALM_MANAGEMENT}")
    secret = find(DOCS, "Secret", KEYCLOAK_SETUP_CLIENT_SECRET)["stringData"][KEYCLOAK_SETUP_SECRET_KEY]

    def other_secret(realm):
        [c for c in realm["clients"] if c["clientId"] == KEYCLOAK_SETUP_CLIENT][0]["secret"] = "other"

    def lost_role(realm):
        realm[roles] = [r for r in realm[roles] if r["name"] != "manage-users"]

    def lost_scope(realm):
        realm[f"clients/id-{KEYCLOAK_SETUP_CLIENT}/default-client-scopes"] = []

    for broken, why in ((other_secret, "it cannot log in: Invalid client"),
                        (lost_role, "(it lacks manage-users of realm-management)"),
                        (lost_scope, "the Admin API refuses it (HTTP 401")):
        realm = json.loads(json.dumps(REALM))
        broken(realm)
        status, log, changes, realm = keycloak_setup_run(realm, KEYCLOAK_SETUP_PLAN="/dev/null")
        assert status == 0 and "logging in as admin of the master realm" in log[1], (broken.__name__, log)
        assert why in log[1], (broken.__name__, log)
        assert all(KEYCLOAK_SETUP_CLIENT in c for c in changes), (broken.__name__, changes)
        assert secret not in "".join(changes + log), (broken.__name__, changes, log)
        assert keycloak_setup_sorted(realm) == keycloak_setup_sorted(REALM), (broken.__name__, changes)


def check_script_fails_with_the_reason_last():
    status, log, changes, _ = keycloak_setup_run(
        keycloak_setup_older_realm(), REFUSE=f"create clients/id-{HARBOR}/protocol-mappers")
    assert status == 1 and log[-1] == (
        'FAILED: step "add mapper harbor-roles-mapper to client otterscale-harbor" failed: HTTP 403 Forbidden'), log
    assert not [c for c in changes if "groups-mapper" in c], changes


def check_script_says_what_keycloak_answered():
    log_command = keycloak_setup_env(DOCS)["KEYCLOAK_LOG_COMMAND"]["value"]
    labels = find(DOCS, "StatefulSet", f"{RELEASE}-keycloak")["spec"]["template"]["metadata"]["labels"]
    assert f"-n {NS} " in log_command, log_command
    for label in ("app.kubernetes.io/name", "app.kubernetes.io/instance"):
        assert f"{label}={labels[label]}" in log_command, (log_command, labels)
    realm = realm_state(DOCS, RELEASE)
    for answer in (500, 302):
        status, log, _, _ = keycloak_setup_run(realm, answer)
        assert status == 1 and f"HTTP {answer}, not 200" in log[-1] and log_command in log[-1], log
        assert "no answer" not in log[-1], log
    with http_answers(200) as url:
        pass
    status, log, _, _ = keycloak_setup_run(realm, KEYCLOAK_URL=url)
    assert status == 1 and "no answer from" in log[-1] and "Connection refused" in log[-1], log
    status, log, _, _ = keycloak_setup_run(realm, 200, 503, KC_CLI_CLIENT_SECRET="other", KC_CLI_PASSWORD="other")
    assert status == 1 and "HTTP 503, not 200" in log[-1], log
    assert not [line for line in log if "by hand, as" in line], log


def check_script_leaves_a_mapper_of_another_type():
    realm = json.loads(json.dumps(REALM))
    realm[f"clients/id-{HARBOR}/protocol-mappers/models"].append(
        {"id": "id-groups-mapper", "name": "groups-mapper", "protocolMapper": "oidc-hardcoded-claim-mapper",
         "config": {"claim.name": "groups"}})
    names_it = 'left mapper "groups-mapper" alone, which writes claim groups too'
    status, log, changes, _ = keycloak_setup_run(realm)
    assert status == 0 and changes == [], (log, changes)
    assert "left mapper groups-mapper alone" in log[-2] and "oidc-hardcoded-claim-mapper" in log[-2], log
    assert [line for line in log if names_it in line], log
    realm["serverinfo"] = [serverinfo(*(t for t in MAPPER_TYPES if t != PLUGIN))]
    status, log, _, _ = keycloak_setup_run(realm)
    assert status == 1 and [line for line in log if names_it in line], log

    realm = json.loads(json.dumps(REALM))
    mapper = realm[f"clients/id-{HARBOR}/protocol-mappers/models"][0]
    mapper["protocolMapper"] = "oidc-hardcoded-claim-mapper"
    status, log, changes, _ = keycloak_setup_run(realm)
    assert status == 1 and changes == [] and log[-1].endswith("rename or remove it"), (log, changes)


def check_script_ends_by_itself_when_keycloak_hangs():
    for limit, why in [
        ({"lines": {"KCADM_TIMEOUT_SECONDS=60": "KCADM_TIMEOUT_SECONDS=2"}}, "no answer from Keycloak within 2s"),
        ({"KEYCLOAK_DEADLINE_SECONDS": "62"},
         "the job's own time ran out: it has 2s for this step and all before it"),
    ]:
        start = time.monotonic()
        status, log, _, _ = keycloak_setup_run(realm_state(DOCS, RELEASE), HANG="config credentials", **limit)
        assert time.monotonic() - start < HANG_SECONDS, "the script waited for kcadm.sh"
        assert status == 1 and log[-1] == f'FAILED: step "log in to Keycloak" failed: {why}', log
        assert not [line for line in log if "by hand, as" in line], log


def check_script_prints_the_manual_steps_when_nobody_can_log_in():
    status, log, changes, _ = keycloak_setup_run(
        keycloak_setup_older_realm(), KC_CLI_PASSWORD="changed since the install")
    assert status == 1 and changes == [] and "admin of the master realm cannot log in" in log[-1], log
    assert "\n".join(log[:-1]).strip().endswith(keycloak_setup_readme_steps().strip()), log


if __name__ == "__main__":
    DOCS = render_otterscale()
    NEW = keycloak_setup_run(realm_state(DOCS, RELEASE))
    REALM = NEW[-1]
    run([check_job_runs_on_install_and_upgrade, check_switch_turns_the_job_off, check_no_job_without_keycloak,
         check_job_runs_the_chart_script, check_script_parses, check_job_lifecycle,
         check_plan_is_the_realm_settings, check_plan_follows_the_dashboard_client, check_plan_follows_the_admin_group,
         check_plan_without_harbor_has_no_harbor_settings, check_plan_gives_the_admin_api_scope_where_the_realm_does,
         check_nobody_gets_a_role_that_reads_every_client, check_realm_that_does_not_parse_fails_the_render,
         check_default_keycloak_makes_the_admin_api_scope, check_job_uses_keycloaks_image_service_and_admin,
         check_job_image_follows_keycloaks_digest, check_job_url_follows_keycloaks_path_and_port,
         check_failure_names_the_log_to_read, check_wait_seconds_is_a_positive_whole_number,
         check_realm_has_the_setup_client,
         check_setup_client_secret_outlives_its_release, check_no_setup_client_without_the_job,
         check_job_gets_the_client_secret, check_job_makes_the_client_the_realm_has, check_job_prints_the_readme_steps,
         check_job_names_what_the_steps_placeholders_stand_for, check_readme_steps_make_the_client_the_chart_expects,
         check_script_sets_up_a_new_realm_once, check_script_waits_for_keycloak_and_tries_again,
         check_script_brings_an_older_realm_to_the_same_settings,
         check_script_keeps_harbors_admins_wherever_it_stops, check_script_stops_without_the_plugin,
         check_script_waits_for_the_keycloak_that_has_the_plugin,
         check_script_waits_for_the_keycloak_that_makes_the_admin_api_scope,
         check_script_tries_until_the_time_is_up_while_older_keycloaks_answer, check_script_puts_changed_mappers_back,
         check_script_names_other_mappers_of_the_claim,
         check_script_makes_the_admin_group_when_the_realm_has_none,
         check_script_names_other_groups_named_like_the_admin_group, check_script_repairs_its_client_as_the_admin,
         check_script_fails_with_the_reason_last, check_script_says_what_keycloak_answered,
         check_script_leaves_a_mapper_of_another_type, check_script_ends_by_itself_when_keycloak_hangs,
         check_script_prints_the_manual_steps_when_nobody_can_log_in])
