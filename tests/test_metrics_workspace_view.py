"""A tenant's own ServiceAccount can query its namespace's metrics through the
OtterScale server: the server has the agent verify the token (TokenReview) and
check that the ServiceAccount may get pods in that namespace
(SubjectAccessReview). So the agent may send both reviews, and the chart ships
otterscale:metrics-workspace-view for tenants to bind with a RoleBinding."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import find, render, run  # noqa: E402

CHART = os.path.join(os.path.dirname(__file__), "..", "otterscale-agent")
NS = "otterscale-system"
REQUIRED = ["--set", "agent.joinToken=t", "--set", "tenantOperator.harbor.robot.secret=s"]
NAME = "otterscale:metrics-workspace-view"


def docs(release="otterscale-agent", *extra):
    return render(release, CHART, NS, *REQUIRED, *extra)


def check_agent_can_review_tokens():
    # system:auth-delegator is built in and grants only create on
    # tokenreviews and subjectaccessreviews.
    bindings = [d for d in docs() if d["kind"] == "ClusterRoleBinding"
                and d["roleRef"]["name"] == "system:auth-delegator"]
    assert len(bindings) == 1, bindings
    assert bindings[0]["roleRef"]["kind"] == "ClusterRole", bindings[0]["roleRef"]
    assert bindings[0]["subjects"] == [
        {"kind": "ServiceAccount", "name": "otterscale-agent", "namespace": NS}], bindings[0]["subjects"]


def check_rule_is_get_pods_only():
    role = find(docs(), "ClusterRole", NAME)
    assert role["rules"] == [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get"]}], role["rules"]


def check_not_aggregated():
    # An aggregate-to label would fold it into view, edit or admin, and with
    # them into every binding of those roles.
    role = find(docs(), "ClusterRole", NAME)
    labels = role["metadata"].get("labels") or {}
    assert not [k for k in labels if k.startswith("rbac.authorization.k8s.io/aggregate-to-")], labels
    assert "aggregationRule" not in role, role["aggregationRule"]


def check_bound_to_nobody():
    for d in docs():
        if d["kind"] in ("ClusterRoleBinding", "RoleBinding"):
            assert d["roleRef"]["name"] != NAME, f"{d['kind']}/{d['metadata']['name']} binds {NAME}"


def check_name_is_fixed():
    # Tenant charts bind it by this name on every cluster; it must not follow the release name.
    find(docs("other-release"), "ClusterRole", NAME)


if __name__ == "__main__":
    run([check_agent_can_review_tokens, check_rule_is_get_pods_only, check_not_aggregated,
         check_bound_to_nobody, check_name_is_fixed])
