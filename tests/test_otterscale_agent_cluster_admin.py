import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import find, render, run, template  # noqa: E402

TESTS = os.path.dirname(__file__)
CHART = os.path.join(TESTS, "..", "otterscale-agent")
RELEASE = "otterscale-agent"
NS = "otterscale-system"
REQUIRED = ["--set", "agent.joinToken=t", "--set", "tenantOperator.harbor.robot.secret=s"]
BINDING = f"{RELEASE}-cluster-admin"
USER = "2ae606b7-ff7c-4c47-be76-8371963ee3c5"
GROUP = "3f2b8c1e-7a4d-4e9b-9c65-0d1e2f3a4b5c"


def docs(*extra):
    return render(RELEASE, CHART, NS, *REQUIRED, *extra)


def bindings(d):
    return [x for x in d if x["kind"] == "ClusterRoleBinding" and x["metadata"]["name"] == BINDING]


def user(name):
    return {"kind": "User", "name": name, "apiGroup": "rbac.authorization.k8s.io"}


def group(name):
    return {"kind": "Group", "name": name, "apiGroup": "rbac.authorization.k8s.io"}


def check_defaults_bind_nobody():
    assert bindings(docs()) == [], "the defaults list nobody, so there is nothing to bind"


def check_users_only():
    crb = find(docs("--set", f"clusterAdmin.users[0]={USER}"), "ClusterRoleBinding", BINDING)
    assert crb["subjects"] == [user(USER)], crb["subjects"]
    assert crb["roleRef"] == {"kind": "ClusterRole", "name": "cluster-admin",
                              "apiGroup": "rbac.authorization.k8s.io"}, crb["roleRef"]


def check_groups_only():
    crb = find(docs("--set", f"clusterAdmin.groups[0]={GROUP}"), "ClusterRoleBinding", BINDING)
    assert crb["subjects"] == [group(GROUP)], crb["subjects"]
    assert crb["roleRef"]["name"] == "cluster-admin", crb["roleRef"]


def check_users_and_groups():
    crb = find(docs("--set", f"clusterAdmin.users[0]={USER}",
                    "--set", f"clusterAdmin.groups[0]={GROUP}"), "ClusterRoleBinding", BINDING)
    assert crb["subjects"] == [user(USER), group(GROUP)], crb["subjects"]


def check_a_client_role_is_a_group_too():
    crb = find(docs("--set", "clusterAdmin.groups[0]=oidc:ops-team"), "ClusterRoleBinding", BINDING)
    assert crb["subjects"] == [group("oidc:ops-team")], crb["subjects"]


def check_refuses_what_is_no_group_id():
    for name in ("ops-team", "system:authenticated", "oidc:", "", GROUP.upper(), f"{GROUP}x", f"oidc:{GROUP}",
                 f"oidc:{GROUP.upper()}"):
        extra = ["--set-string", f"clusterAdmin.groups[0]={GROUP}", "--set-string", f"clusterAdmin.groups[1]={name}"]
        r = template(RELEASE, CHART, NS, *REQUIRED, *extra)
        assert r.returncode != 0 and f'clusterAdmin.groups: "{name}" must be the ID' in r.stderr, (name, r.stderr[:300])
        assert bindings(docs(*extra, "--set", "clusterAdmin.enabled=false")) == [], name


def check_disabled_binds_nobody():
    d = docs("--set", "clusterAdmin.enabled=false",
             "--set", f"clusterAdmin.users[0]={USER}", "--set", f"clusterAdmin.groups[0]={GROUP}")
    assert bindings(d) == [], "clusterAdmin.enabled=false must drop the binding whatever it lists"


if __name__ == "__main__":
    run([check_defaults_bind_nobody, check_users_only, check_groups_only,
         check_users_and_groups, check_a_client_role_is_a_group_too, check_refuses_what_is_no_group_id,
         check_disabled_binds_nobody])
