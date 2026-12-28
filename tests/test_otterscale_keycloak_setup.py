"""otterscale runs a Job on every install and upgrade that brings an existing
Keycloak realm to the settings files/keycloak-realm.json seeds a new one with:
--import-realm skips a realm that already exists. These tests check what the
Job is given; what it does against Keycloak is in files/keycloak-setup.sh."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))

from render import (  # noqa: E402
    container, find, keycloak_client, keycloak_realm, render, render_otterscale, run, template,
    OTTERSCALE_CHART as CHART, OTTERSCALE_DASHBOARD_CLIENT as DASHBOARD, OTTERSCALE_HARBOR_CLIENT as HARBOR,
    OTTERSCALE_NAMESPACE as NS, OTTERSCALE_RELEASE as RELEASE, OTTERSCALE_REQUIRED as REQUIRED,
)

KEYCLOAK_SETUP = f"{RELEASE}-keycloak-setup"
# The client the Job logs in as, its Secret, and what it needs on Keycloak
# 26.8.2: without kc-admin-api in its scopes the Admin API answers 401 to any
# token, and changing a mapper takes manage-realm (both seen on 26.8.2).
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
    """The plan's settings as tuples, mapper configs as dicts."""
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


# The mapper of an earlier chart that writes Keycloak group names to Harbor's
# tokens: the last setting of a plan with Harbor, since the Harbor an upgrade
# replaces still reads it.
KEYCLOAK_SETUP_NO_GROUPS_MAPPER = ("no-mapper", HARBOR, "groups-mapper", "oidc-group-membership-mapper")


def keycloak_setup_admin_permissions(dashboard):
    """The plan's settings that let the dashboard's service account see the
    dashboard client, and platform admins manage it and the groups, and no
    more, in this order. A role of realm-management must be given before the
    switch, a policy after it, and whatever refers to a policy after that
    policy."""
    return [
        ("service-account-roles", dashboard, KEYCLOAK_SETUP_REALM_MANAGEMENT, "query-clients", "view-users"),
        ("admin-permissions",),
        ("policy", "role", "otterscale-platform-admin", f"roles={dashboard}/admin"),
        ("policy", "user", "otterscale-dashboard-service-account", f"users={dashboard}"),
        ("policy", "aggregate", "otterscale-dashboard-viewer", "decisionStrategy=AFFIRMATIVE",
         "policies=otterscale-dashboard-service-account,otterscale-platform-admin"),
        ("permission", "scope", "otterscale-dashboard-client-view", "resourceType=Clients",
         f"resources={dashboard}", "scopes=view", "policies=otterscale-dashboard-viewer"),
        ("permission", "scope", "otterscale-dashboard-client-manage", "resourceType=Clients",
         f"resources={dashboard}", "scopes=manage,map-roles", "policies=otterscale-platform-admin"),
        ("permission", "scope", "otterscale-groups-manage", "resourceType=Groups",
         "resources=Groups", "scopes=manage,view", "policies=otterscale-platform-admin"),
    ]


def check_plan_is_the_realm_settings():
    # The same settings a new realm gets, taken from the realm the chart seeds.
    d = render_otterscale()
    plan = keycloak_setup_plan(d)
    last = [*keycloak_setup_admin_permissions(DASHBOARD), KEYCLOAK_SETUP_NO_GROUPS_MAPPER]
    assert plan[-len(last):] == last, plan
    plan = plan[:-len(last)]
    assert [s[:3] for s in plan] == [
        ("mapper", DASHBOARD, "roles-mapper"),
        ("mapper", DASHBOARD, "harbor-roles-mapper"),
        ("mapper", HARBOR, "harbor-roles-mapper"),
        ("group-role", "harbor_admin", DASHBOARD),
        ("admin-api-scope", DASHBOARD),
        ("admin-api-scope", KEYCLOAK_SETUP_CLIENT),
    ], plan
    assert plan[3] == ("group-role", "harbor_admin", DASHBOARD, "harbor_admin"), plan[3]
    for setting in plan[:3]:
        mapper = keycloak_setup_realm_mapper(d, setting[1], setting[2])
        assert setting[3:5] == ("openid-connect", "oidc-usermodel-client-role-mapper"), setting
        assert setting[5] == mapper["config"], (setting, mapper)
        assert setting[5]["usermodel.clientRoleMapping.clientId"] == DASHBOARD, setting


def check_plan_follows_the_dashboard_client():
    # The client's ID is a value. Its mappers, Harbor's admin role, the Admin
    # API scope and the admin permissions all name it, so none may keep the
    # default ID.
    plan = keycloak_setup_plan(render_otterscale("--set", "keycloakRealm.clients.dashboard.id=hub"))
    last = [*keycloak_setup_admin_permissions("hub"), KEYCLOAK_SETUP_NO_GROUPS_MAPPER]
    assert plan[-len(last):] == last, plan
    plan = plan[:-len(last)]
    assert [s[:3] for s in plan] == [
        ("mapper", "hub", "roles-mapper"),
        ("mapper", "hub", "harbor-roles-mapper"),
        ("mapper", HARBOR, "harbor-roles-mapper"),
        ("group-role", "harbor_admin", "hub"),
        ("admin-api-scope", "hub"),
        ("admin-api-scope", KEYCLOAK_SETUP_CLIENT),
    ], plan
    assert plan[0][5]["claim.name"] == "resource_access.hub.roles", plan[0]
    for setting in plan[:3]:
        assert setting[5]["usermodel.clientRoleMapping.clientId"] == "hub", setting
    assert DASHBOARD not in json.dumps(plan), plan


def check_plan_follows_the_admin_group():
    plan = keycloak_setup_plan(render_otterscale("--set", "harborOIDC.adminGroup=registry-admins"))
    assert [s for s in plan if s[0] == "group-role"] == [
        ("group-role", "registry-admins", DASHBOARD, "registry-admins")], plan


def check_plan_without_harbor_has_no_harbor_settings():
    plan = keycloak_setup_plan(render_otterscale("--set", "harbor.enabled=false"))
    last = keycloak_setup_admin_permissions(DASHBOARD)
    assert plan[-len(last):] == last, plan
    assert [s[:3] for s in plan[:-len(last)]] == [
        ("mapper", DASHBOARD, "roles-mapper"),
        ("admin-api-scope", DASHBOARD),
        ("admin-api-scope", KEYCLOAK_SETUP_CLIENT),
    ], plan


def check_plan_gives_the_admin_api_scope_where_the_realm_does():
    # A realm from an earlier chart lacks the scope on the dashboard client,
    # which then gets 401 from the Admin API on Keycloak 26.8.2.
    d = render_otterscale()
    realm = keycloak_realm(d, RELEASE)
    want = [c["clientId"] for c in realm["clients"]
            if KEYCLOAK_SETUP_ADMIN_API_SCOPE in c.get("defaultClientScopes", [])]
    got = [s[1] for s in keycloak_setup_plan(d) if s[0] == "admin-api-scope"]
    assert DASHBOARD in want, want
    assert got == want, (got, want)


def check_nobody_gets_a_role_that_reads_every_client():
    # view-clients and manage-clients reach the secret of every client, also
    # the setup client's, which holds manage-realm. Only that client may have
    # one, and the dashboard client's admin role must not bring one along.
    d = render_otterscale()
    realm = keycloak_realm(d, RELEASE)
    roles = {u["username"]: u.get("clientRoles", {}).get(KEYCLOAK_SETUP_REALM_MANAGEMENT) for u in realm["users"]}
    assert roles.pop(f"service-account-{KEYCLOAK_SETUP_CLIENT}") == KEYCLOAK_SETUP_CLIENT_ROLES, roles
    assert roles == {"admin": None, f"service-account-{DASHBOARD}": ["query-clients", "view-users"]}, roles
    assert not [r for r in realm["roles"]["client"][DASHBOARD] if r["composite"]], realm["roles"]


def check_realm_that_does_not_parse_fails_the_render():
    # The plan and the realm's name come from the realm as parsed. One that
    # does not parse used to give the Job an empty plan and no realm name.
    r = template(RELEASE, CHART, NS, *REQUIRED, "--set-string", 'keycloakRealm.clients.dashboard.secret=ab"cd')
    assert r.returncode != 0 and "is not valid JSON" in r.stderr, r.stderr[:300]
    assert "keycloak-realm.json" in r.stderr, r.stderr[:300]
    # No value can take the realm's name out of the file, so a copy of the
    # chart with an edited file stands for a changed one.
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
    # on ("Migrating to 26.8.2" in its upgrading guide). The Job fails on a
    # realm without it, and it runs on every install and upgrade.
    d = render_otterscale()
    job, keycloak = keycloak_setup_container(d)["image"], keycloak_setup_keycloak_container(d)["image"]
    assert job == keycloak, (job, keycloak)
    repository, tag = job.rsplit(":", 1)
    assert repository == "quay.io/keycloak/keycloak", job
    assert tuple(int(n) for n in tag.split(".")) >= (26, 8, 2), tag


def check_job_uses_keycloaks_image_service_and_admin():
    # A tag that is not the default, to see both follow keycloak.image.
    d = render_otterscale("--set", "keycloak.image.tag=26.9.0")
    c = keycloak_setup_container(d)
    keycloak = keycloak_setup_keycloak_container(d)
    assert c["image"] == keycloak["image"] == "quay.io/keycloak/keycloak:26.9.0", (c["image"], keycloak["image"])
    env = keycloak_setup_env(d)
    service = find(d, "Service", f"{RELEASE}-keycloak-http")
    assert 80 in [p["port"] for p in service["spec"]["ports"]], service["spec"]["ports"]
    assert env["KEYCLOAK_URL"]["value"] == f"http://{RELEASE}-keycloak-http:80/auth", env["KEYCLOAK_URL"]
    assert env["KEYCLOAK_REALM"]["value"] == "otterscale", env["KEYCLOAK_REALM"]
    # The password stays in the Secret Keycloak reads it from, and reaches
    # kcadm.sh as KC_CLI_PASSWORD, not as an argument.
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
    # The Job writes its image by itself; Keycloak's comes from its subchart.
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
    # Helm reports only that the Job failed; the reason is in its log.
    for release, ns in ((RELEASE, NS), ("hub", "hub-system")):
        job = f"{release}-keycloak-setup"
        command = keycloak_setup_env(render(release, CHART, ns, *REQUIRED), job)["KEYCLOAK_SETUP_LOG_COMMAND"]
        assert command["value"] == f"kubectl -n {ns} logs job/{job}", command


def check_wait_seconds_is_a_positive_whole_number():
    # The script counts down from it in bash arithmetic, which stops on
    # anything else in its first second, before it can log why.
    for bad in ("10m", "0", "-5", "1.5", ""):
        r = template(RELEASE, CHART, NS, *REQUIRED, "--set", f"keycloakSetup.waitSeconds={bad}")
        assert r.returncode != 0 and "keycloakSetup.waitSeconds" in r.stderr, (bad, r.stderr[:300])
    # Not validated without the Job: nothing reads it then.
    render_otterscale("--set", "keycloakSetup.waitSeconds=10m", "--set", "keycloakSetup.enabled=false")
    d = render_otterscale("--set", "keycloakSetup.waitSeconds=900")
    assert keycloak_setup_env(d)["KEYCLOAK_WAIT_SECONDS"]["value"] == "900"
    # The Job's own deadline is a backstop past the script's.
    assert find(d, "Job", KEYCLOAK_SETUP)["spec"]["activeDeadlineSeconds"] == 1200


def keycloak_setup_mounted_file(docs, path):
    """The ConfigMap file at path in the Job's container: path must be where
    the ConfigMap is mounted, and the key must be in it."""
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
    """The ConfigMap file the Job's env_name names."""
    return keycloak_setup_mounted_file(docs, keycloak_setup_env(docs)[env_name]["value"])


def keycloak_setup_script(docs):
    """The script the Job's container runs, from the ConfigMap."""
    command = keycloak_setup_container(docs)["command"]
    assert command[:-1] == ["/bin/bash"], command
    return keycloak_setup_mounted_file(docs, command[-1])


def check_job_runs_the_chart_script():
    # bash runs an empty script with exit 0: the hook would succeed having
    # done nothing.
    with open(KEYCLOAK_SETUP_SCRIPT) as f:
        script = f.read()
    assert script.strip(), f"{KEYCLOAK_SETUP_SCRIPT} is empty"
    d = render_otterscale()
    assert keycloak_setup_script(d) == script, "the Job's script is not files/keycloak-setup.sh"
    # It sources common.sh from its own folder.
    with open(KEYCLOAK_SETUP_COMMON) as f:
        common = f.read()
    folder = os.path.dirname(keycloak_setup_container(d)["command"][-1])
    assert common.strip() and keycloak_setup_mounted_file(d, f"{folder}/common.sh") == common, folder


def check_script_parses():
    # The script only ever runs in a cluster; a syntax error would otherwise
    # show first as a failed install or upgrade.
    assert shutil.which("bash"), "bash is needed to check the syntax of the Job's script"
    d = render_otterscale()
    folder = os.path.dirname(keycloak_setup_container(d)["command"][-1])
    for script in (keycloak_setup_script(d), keycloak_setup_mounted_file(d, f"{folder}/common.sh")):
        r = subprocess.run(["bash", "-n"], input=script, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def check_job_lifecycle():
    # Not the default waitSeconds, so that a fixed number shows.
    wait = 900
    d = render_otterscale("--set", f"keycloakSetup.waitSeconds={wait}")
    job = find(d, "Job", KEYCLOAK_SETUP)
    # The Job stays until the next run, so its log shows what it changed.
    annotations = job["metadata"]["annotations"]
    assert annotations["helm.sh/hook-delete-policy"] == "before-hook-creation", annotations
    # One pod, one log: the script retries by itself, and Helm reports the
    # failure once that pod has failed.
    assert job["spec"]["backoffLimit"] == 0, job["spec"]["backoffLimit"]
    pod = job["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "Never", pod["restartPolicy"]
    # The script gives up by itself after waitSeconds, with its reason in the
    # log; a deadline before that would kill it without one.
    waits = keycloak_setup_env(d)["KEYCLOAK_WAIT_SECONDS"]
    assert waits["value"] == str(wait), waits
    assert job["spec"]["activeDeadlineSeconds"] > wait, job["spec"]["activeDeadlineSeconds"]
    # kcadm.sh keeps its login in a file, which the script puts under /tmp.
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
    # It holds what the client in Keycloak has, maybe put there by hand. A
    # rollback to a chart without it, a usual step after a failed upgrade,
    # would delete it otherwise, and the next render make one Keycloak does
    # not know.
    secret = find(render_otterscale(), "Secret", KEYCLOAK_SETUP_CLIENT_SECRET)
    assert secret["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep", secret["metadata"]


def check_no_setup_client_without_the_job():
    # A Keycloak managed by hand gets no client holding manage-realm.
    d = render_otterscale("--set", "keycloakSetup.enabled=false")
    clients = [c["clientId"] for c in keycloak_realm(d, RELEASE)["clients"]]
    assert KEYCLOAK_SETUP_CLIENT not in clients, clients
    users = [u.get("serviceAccountClientId") for u in keycloak_realm(d, RELEASE)["users"]]
    assert KEYCLOAK_SETUP_CLIENT not in users, users
    assert ("Secret", KEYCLOAK_SETUP_CLIENT_SECRET) not in [(x["kind"], x["metadata"]["name"]) for x in d]


def check_job_gets_the_client_secret():
    # It reaches kcadm.sh as an environment variable it reads by itself, never
    # as an argument that the pod's process list shows.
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
    # When the client is missing, the Job makes it as a new realm has it, but
    # its secret stays in the Secret: a ConfigMap is no place for it.
    d = render_otterscale()
    made = json.loads(keycloak_setup_mounted(d, "KEYCLOAK_SETUP_CLIENT_FILE"))
    seeded = keycloak_client(keycloak_realm(d, RELEASE), KEYCLOAK_SETUP_CLIENT)
    assert "secret" not in made, made
    assert made == {k: v for k, v in seeded.items() if k != "secret"}, (made, seeded)


def keycloak_setup_readme_steps():
    """The manual steps in README.md."""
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
    # Keycloak's name is the release's when that has "keycloak" in it.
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
    # The README cannot take the chart's names from its helpers: pin them.
    steps = keycloak_setup_readme_steps()
    for word in [KEYCLOAK_SETUP_CLIENT, KEYCLOAK_SETUP_ADMIN_API_SCOPE, "<keycloak>-setup-client-secret",
                 KEYCLOAK_SETUP_SECRET_KEY, KEYCLOAK_SETUP_REALM_MANAGEMENT, *KEYCLOAK_SETUP_CLIENT_ROLES]:
        assert word in steps, word


if __name__ == "__main__":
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
         check_job_names_what_the_steps_placeholders_stand_for, check_readme_steps_make_the_client_the_chart_expects])
