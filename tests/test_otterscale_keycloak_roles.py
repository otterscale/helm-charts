"""otterscale seeds the Keycloak realm and Harbor's OIDC settings so that the
dashboard client's roles are the only authorization names: the roles claim the
server reads holds only that client's roles, and Harbor reads the same roles
from a top-level harbor_roles claim, its admins being the holders of a client
role named after harborOIDC.adminGroup. Harbor reads those settings only at
startup, so these tests also pin the side effect of Harbor's chart that makes
every chart upgrade restart harbor-core."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import (  # noqa: E402
    find, keycloak_client, keycloak_realm, render_otterscale, run, template,
    OTTERSCALE_CHART as CHART, OTTERSCALE_DASHBOARD_CLIENT as DASHBOARD, OTTERSCALE_HARBOR_CLIENT as HARBOR,
    OTTERSCALE_NAMESPACE as NS, OTTERSCALE_RELEASE as RELEASE, OTTERSCALE_REQUIRED as REQUIRED,
)

ROLES_CLAIM = "harbor_roles"
CLIENT_ROLE_MAPPER = "oidc-usermodel-client-role-mapper"
# Harbor's own Secret values: on an upgrade its chart reads them back from the
# cluster with lookup, and under helm template, which has no cluster to look
# in, it generates them afresh. Pinning them stands in for that upgrade.
KEYCLOAK_ROLES_HARBOR_SECRETS = [
    "--set", "harbor.core.secret=0123456789abcdef",
    "--set", "harbor.core.xsrfKey=0123456789abcdef0123456789abcdef",
    "--set", "harbor.jobservice.secret=0123456789abcdef",
]


def keycloak_roles_realm(docs):
    return keycloak_realm(docs, RELEASE)


def keycloak_roles_harbor_config(docs):
    secret = find(docs, "Secret", "otterscale-harbor-oidc-config")
    return json.loads(secret["stringData"]["CONFIG_OVERWRITE_JSON"])


def keycloak_roles_mappers(client, claim):
    return [m for m in client.get("protocolMappers", []) if m["config"].get("claim.name") == claim]


def keycloak_roles_flags(mapper):
    c = mapper["config"]
    return {k: c.get(k) for k in ("id.token.claim", "access.token.claim", "userinfo.token.claim")}


def check_roles_claim_takes_dashboard_roles_only():
    # Without a client, Keycloak's client role mapper merges the user's roles
    # from every client into the claim: account's default roles, and any other
    # client's "admin", which the server would take as a platform admin. Seen
    # on Keycloak 26.8.2: a user's claim held account's three default roles,
    # and another client's "admin" passed the server's platform admin check.
    for extra, dashboard in (([], DASHBOARD), (["--set", "keycloakRealm.clients.dashboard.id=hub"], "hub"),
                             (["--set", "harbor.enabled=false"], DASHBOARD)):
        realm = keycloak_roles_realm(render_otterscale(*extra))
        mappers = keycloak_roles_mappers(keycloak_client(realm, dashboard), f"resource_access.{dashboard}.roles")
        assert len(mappers) == 1, (extra, mappers)
        assert mappers[0]["protocolMapper"] == CLIENT_ROLE_MAPPER, mappers[0]
        assert mappers[0]["config"].get("usermodel.clientRoleMapping.clientId") == dashboard, (extra, mappers[0])


def check_harbor_roles_claim():
    # Harbor reads groups from one top-level claim, and from different tokens
    # by entry point: the dashboard's access token when the dashboard calls it,
    # its own ID token and userinfo when the user logs in to it directly.
    for extra, dashboard in (([], DASHBOARD), (["--set", "keycloakRealm.clients.dashboard.id=hub"], "hub")):
        realm = keycloak_roles_realm(render_otterscale(*extra))
        want = {
            dashboard: {"id.token.claim": "false", "access.token.claim": "true", "userinfo.token.claim": "false"},
            HARBOR: {"id.token.claim": "true", "access.token.claim": "true", "userinfo.token.claim": "true"},
        }
        for client_id, flags in want.items():
            mappers = keycloak_roles_mappers(keycloak_client(realm, client_id), ROLES_CLAIM)
            assert len(mappers) == 1, (extra, client_id, mappers)
            m = mappers[0]
            assert m["protocolMapper"] == CLIENT_ROLE_MAPPER, m
            assert m["config"].get("usermodel.clientRoleMapping.clientId") == dashboard, (extra, m)
            assert m["config"].get("multivalued") == "true", m
            assert m["config"].get("jsonType.label") == "String", m
            assert keycloak_roles_flags(m) == flags, (extra, client_id, m)


def check_tokens_have_no_keycloak_groups():
    # A server that turns a token's groups into cluster groups, as v1.6.1 does,
    # would take a Keycloak group named "admin" as a platform admin. It also
    # takes a token of the Harbor client whose user has a role of the dashboard
    # client: Keycloak then puts the dashboard client in the token's audience.
    realm = keycloak_roles_realm(render_otterscale())
    for client_id in (DASHBOARD, HARBOR):
        client = keycloak_client(realm, client_id)
        kinds = [m["protocolMapper"] for m in client["protocolMappers"]]
        assert "oidc-group-membership-mapper" not in kinds, (client_id, kinds)
        assert not keycloak_roles_mappers(client, "groups"), (client_id, client["protocolMappers"])


def check_harbor_admin_client_role():
    for extra, group, dashboard in (
            ([], "harbor_admin", DASHBOARD),
            (["--set", "harborOIDC.adminGroup=registry-admins"], "registry-admins", DASHBOARD),
            (["--set", "keycloakRealm.clients.dashboard.id=hub"], "harbor_admin", "hub")):
        d = render_otterscale(*extra)
        realm = keycloak_roles_realm(d)
        roles = [r["name"] for r in realm["roles"]["client"][dashboard]]
        assert sorted(roles) == sorted(["admin", group]), (extra, roles)
        groups = [g for g in realm["groups"] if g["path"] == f"/{group}"]
        assert len(groups) == 1, (extra, realm["groups"])
        assert groups[0]["name"] == group, groups[0]
        assert groups[0].get("clientRoles") == {dashboard: [group]}, (extra, groups[0])
        admin = [u for u in realm["users"] if u["username"] == "admin"][0]
        assert admin["groups"] == [f"/{group}"], (extra, admin)
        assert keycloak_roles_harbor_config(d)["oidc_admin_group"] == group, extra


def check_dashboard_knows_the_harbor_admin_grant():
    # It must be the role that makes Harbor admins, whatever it is named: the
    # dashboard refuses to create, assign or delete a grant of that name.
    for extra, group in (([], "harbor_admin"), (["--set", "harborOIDC.adminGroup=registry-admins"], "registry-admins")):
        d = render_otterscale(*extra)
        config = find(d, "ConfigMap", f"{RELEASE}-dashboard-config")["data"]
        assert config["HARBOR_ADMIN_GRANT"] == group, (extra, config)
        assert keycloak_roles_harbor_config(d)["oidc_admin_group"] == group, extra
    # Keycloak keeps the role when Harbor goes, and Harbor may come later.
    config = find(render_otterscale("--set", "harbor.enabled=false"), "ConfigMap", f"{RELEASE}-dashboard-config")
    assert config["data"]["HARBOR_ADMIN_GRANT"] == "harbor_admin", config["data"]
    config = find(render_otterscale("--set", "keycloak.enabled=false"), "ConfigMap", f"{RELEASE}-dashboard-config")
    assert "HARBOR_ADMIN_GRANT" not in config["data"], config["data"]


def check_admin_group_is_not_admin():
    # The dashboard client's "admin" role already exists and makes its holders
    # platform admins; Harbor's admin role must be another one.
    r = template(RELEASE, CHART, NS, *REQUIRED, "--set", "harborOIDC.adminGroup=admin")
    assert r.returncode != 0 and "harborOIDC.adminGroup" in r.stderr, r.stderr[:300]
    r = template(RELEASE, CHART, NS, *REQUIRED, "--set", "harborOIDC.adminGroup=admin", "--set", "harbor.enabled=false")
    assert r.returncode == 0, f"no Harbor, no Harbor admin role: {r.stderr[:300]}"
    r = template(RELEASE, CHART, NS, *REQUIRED, "--set", "harborOIDC.adminGroup=admin",
                 "--set", "keycloak.enabled=false")
    assert r.returncode == 0, f"no Keycloak from this chart, no realm to make the role in: {r.stderr[:300]}"


def check_harbor_reads_harbor_roles():
    # harborOIDC.groupsClaim is a value of earlier charts that a values file
    # may still carry: it is ignored.
    for extra in ([], ["--set", "harborOIDC.groupsClaim=groups"]):
        d = render_otterscale(*extra)
        config = keycloak_roles_harbor_config(d)
        assert config["oidc_groups_claim"] == ROLES_CLAIM, (extra, config)
        assert config["oidc_client_id"] == HARBOR, (extra, config)
        keycloak_client(keycloak_roles_realm(d), HARBOR)


def check_harbor_core_restarts_on_every_render():
    # Harbor reads its OIDC settings (CONFIG_OVERWRITE_JSON) only at startup,
    # and nothing in this chart restarts harbor-core when they change: Harbor's
    # chart writes the pod annotations through toYaml, so a checksum of that
    # Secret cannot go in. An upgrade reaches harbor-core only because Harbor's
    # chart 1.19.4 generates a new token certificate (genCA) into its core
    # Secret on every render while core.secretName and core.tokenKey are unset,
    # which changes the pod template's checksum/secret. When this fails, that
    # side effect is gone: add a restart of harbor-core on upgrade before
    # relying on chart upgrades to apply new OIDC settings.
    def templates(*extra):
        return [find(render_otterscale(*KEYCLOAK_ROLES_HARBOR_SECRETS, *extra), "Deployment",
                     f"{RELEASE}-harbor-core")["spec"]["template"] for _ in range(2)]

    first, second = templates()
    assert first != second, "harbor-core's pod template is the same across two renders"
    # The control: with the token certificate pinned too, nothing else differs,
    # so the difference above is that certificate.
    first, second = templates("--set", "harbor.core.tokenKey=k", "--set", "harbor.core.tokenCert=c")
    assert first == second, "harbor-core's pod template differs for a reason other than the token certificate"


def check_without_harbor():
    d = render_otterscale("--set", "harbor.enabled=false")
    realm = keycloak_roles_realm(d)
    text = json.dumps(realm)
    assert ROLES_CLAIM not in text, "harbor_roles without Harbor"
    assert "harbor_admin" not in text, "harbor_admin without Harbor"
    # Besides the dashboard's, only the client the setup Job logs in as, by
    # the name the chart gives the Job.
    job = find(d, "Job", f"{RELEASE}-keycloak-setup")["spec"]["template"]["spec"]["containers"][0]
    setup = [e["value"] for e in job["env"] if e["name"] == "KEYCLOAK_SETUP_CLIENT"]
    assert [c["clientId"] for c in realm["clients"]] == [DASHBOARD, *setup], realm["clients"]
    assert [r["name"] for r in realm["roles"]["client"][DASHBOARD]] == ["admin"], realm["roles"]
    secrets = [x["metadata"]["name"] for x in d if x["kind"] == "Secret"]
    assert "otterscale-harbor-oidc-config" not in secrets, secrets


if __name__ == "__main__":
    run([check_roles_claim_takes_dashboard_roles_only, check_harbor_roles_claim,
         check_tokens_have_no_keycloak_groups, check_harbor_admin_client_role,
         check_dashboard_knows_the_harbor_admin_grant, check_admin_group_is_not_admin,
         check_harbor_reads_harbor_roles, check_harbor_core_restarts_on_every_render, check_without_harbor])
