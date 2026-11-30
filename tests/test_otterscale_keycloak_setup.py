"""otterscale runs a Job on every install and upgrade that brings an existing
Keycloak realm to the settings files/keycloak-realm.json seeds a new one with:
--import-realm skips a realm that already exists. These tests check what the
Job is given; what it does against Keycloak is in files/keycloak-setup.sh."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import container, find, keycloak_client, keycloak_realm, render, run  # noqa: E402

CHART = os.path.join(os.path.dirname(__file__), "..", "otterscale")
RELEASE = "otterscale"
NS = "otterscale-system"
REQUIRED = [
    "--set", "externalURL=https://otterscale.example.com",
    "--set", "harbor.externalURL=https://harbor.example.com",
    "--set", "tunnel.externalURL=https://192.0.2.1:30300",
]
KEYCLOAK_SETUP = f"{RELEASE}-keycloak-setup"
DASHBOARD = "otterscale-dashboard"
HARBOR = "otterscale-harbor"


def keycloak_setup_docs(*extra):
    return render(RELEASE, CHART, NS, *REQUIRED, *extra)


def check_job_runs_on_install_and_upgrade():
    job = find(keycloak_setup_docs(), "Job", KEYCLOAK_SETUP)
    hooks = job["metadata"]["annotations"]["helm.sh/hook"].split(",")
    assert sorted(hooks) == ["post-install", "post-upgrade"], hooks


def keycloak_setup_plan(docs):
    """The plan's settings as tuples, mapper configs as dicts."""
    text = find(docs, "ConfigMap", KEYCLOAK_SETUP)["data"]["plan.tsv"]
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
    assert keycloak_setup_absent(keycloak_setup_docs("--set", "keycloakSetup.enabled=false"))


def check_no_job_without_keycloak():
    assert keycloak_setup_absent(keycloak_setup_docs("--set", "keycloak.enabled=false"))


def check_plan_is_the_realm_settings():
    # The same settings a new realm gets, taken from the realm the chart seeds.
    d = keycloak_setup_docs()
    plan = keycloak_setup_plan(d)
    assert [s[:3] for s in plan] == [
        ("mapper", DASHBOARD, "roles-mapper"),
        ("mapper", DASHBOARD, "harbor-roles-mapper"),
        ("mapper", HARBOR, "harbor-roles-mapper"),
        ("group-role", "harbor_admin", DASHBOARD),
    ], plan
    assert plan[3] == ("group-role", "harbor_admin", DASHBOARD, "harbor_admin"), plan[3]
    for setting in plan[:3]:
        mapper = keycloak_setup_realm_mapper(d, setting[1], setting[2])
        assert setting[3:5] == ("openid-connect", "oidc-usermodel-client-role-mapper"), setting
        assert setting[5] == mapper["config"], (setting, mapper)
        assert setting[5]["usermodel.clientRoleMapping.clientId"] == DASHBOARD, setting


def check_plan_follows_the_admin_group():
    plan = keycloak_setup_plan(keycloak_setup_docs("--set", "harborOIDC.adminGroup=registry-admins"))
    assert plan[-1] == ("group-role", "registry-admins", DASHBOARD, "registry-admins"), plan


def check_plan_without_harbor_is_the_roles_claim_only():
    plan = keycloak_setup_plan(keycloak_setup_docs("--set", "harbor.enabled=false"))
    assert [s[:3] for s in plan] == [("mapper", DASHBOARD, "roles-mapper")], plan


def check_job_uses_keycloaks_image_service_and_admin():
    d = keycloak_setup_docs("--set", "keycloak.image.tag=26.8.2")
    pod = find(d, "Job", KEYCLOAK_SETUP)["spec"]["template"]["spec"]
    c = container(pod, "keycloak-setup")
    keycloak = container(find(d, "StatefulSet", f"{RELEASE}-keycloak")["spec"]["template"]["spec"], "keycloak")
    assert c["image"] == keycloak["image"] == "quay.io/keycloak/keycloak:26.8.2", (c["image"], keycloak["image"])
    env = {e["name"]: e for e in c["env"]}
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


def check_failure_names_the_log_to_read():
    # Helm and aidpx report only that the Job failed; the reason is in its log.
    for release, ns in ((RELEASE, NS), ("hub", "hub-system")):
        d = render(release, CHART, ns, *REQUIRED)
        c = container(find(d, "Job", f"{release}-keycloak-setup")["spec"]["template"]["spec"], "keycloak-setup")
        env = {e["name"]: e.get("value") for e in c["env"]}
        assert env["KEYCLOAK_SETUP_LOG_COMMAND"] == f"kubectl -n {ns} logs job/{release}-keycloak-setup", env


if __name__ == "__main__":
    run([check_job_runs_on_install_and_upgrade, check_switch_turns_the_job_off, check_no_job_without_keycloak,
         check_plan_is_the_realm_settings, check_plan_follows_the_admin_group,
         check_plan_without_harbor_is_the_roles_claim_only, check_job_uses_keycloaks_image_service_and_admin,
         check_failure_names_the_log_to_read])
