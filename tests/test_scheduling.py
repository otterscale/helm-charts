"""nodeSelector, tolerations and affinity reach every pod the two otterscale
charts own: the agent and the tenant operator in otterscale-agent, and the
Keycloak Postgres in otterscale (server and dashboard already had them). Unset,
nothing is added: the tenant operator's install.yaml passes through as text."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import find, render, run, template  # noqa: E402

TESTS = os.path.dirname(__file__)
AGENT = os.path.join(TESTS, "..", "otterscale-agent")
OTTERSCALE = os.path.join(TESTS, "..", "otterscale")
NS = "otterscale-system"
AGENT_REQUIRED = ["--set", "agent.joinToken=t", "--set", "tenantOperator.harbor.robot.secret=s"]
OTTERSCALE_REQUIRED = ["-f", os.path.join(OTTERSCALE, "ci", "ip-auto-values.yaml")]

CP = "node-role.kubernetes.io/control-plane"
TOLERATIONS = [{"key": CP, "operator": "Exists", "effect": "NoSchedule"}]
AFFINITY = {"nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [
    {"weight": 100, "preference": {"matchExpressions": [{"key": CP, "operator": "Exists"}]}}]}}
SELECTOR = {"kubernetes.io/os": "linux"}


def placement(prefix):
    return ["--set-json", f"{prefix}nodeSelector={json.dumps(SELECTOR)}",
            "--set-json", f"{prefix}tolerations={json.dumps(TOLERATIONS)}",
            "--set-json", f"{prefix}affinity={json.dumps(AFFINITY)}"]


def pod(docs, kind, name):
    return find(docs, kind, name)["spec"]["template"]["spec"]


def assert_placed(spec):
    assert spec.get("nodeSelector") == SELECTOR, spec.get("nodeSelector")
    assert spec.get("tolerations") == TOLERATIONS, spec.get("tolerations")
    assert spec.get("affinity") == AFFINITY, spec.get("affinity")


def assert_unplaced(spec):
    for k in ("nodeSelector", "tolerations", "affinity"):
        assert k not in spec, (k, spec[k])


def agent(*extra):
    return render("otterscale-agent", AGENT, NS, *AGENT_REQUIRED, *extra)


def check_agent_defaults_unplaced():
    d = agent()
    assert_unplaced(pod(d, "Deployment", "otterscale-agent"))
    assert_unplaced(pod(d, "Deployment", "tenant-operator"))


def check_agent_placed():
    d = agent(*placement(""))
    assert_placed(pod(d, "Deployment", "otterscale-agent"))
    # Each Deployment has its own values.
    assert_unplaced(pod(d, "Deployment", "tenant-operator"))


def check_tenant_operator_placed():
    d = agent(*placement("tenantOperator."))
    spec = pod(d, "Deployment", "tenant-operator")
    assert_placed(spec)
    # The rest of the pod spec survives the round trip.
    assert spec["serviceAccountName"] == "tenant-operator", spec
    assert [c["name"] for c in spec["containers"]] == ["manager"], spec["containers"]
    assert_unplaced(pod(d, "Deployment", "otterscale-agent"))


def check_tenant_operator_other_docs_unchanged():
    def others(docs):
        return [x for x in docs if not (x["kind"] == "Deployment" and x["metadata"]["name"] == "tenant-operator")]
    assert others(agent()) == others(agent(*placement("tenantOperator."))), "documents besides the Deployment changed"


def check_tenant_operator_image_still_rewritten():
    d = agent(*placement("tenantOperator."), "--set", "tenantOperator.images.tenantOperator.repository=r.example/op")
    image = pod(d, "Deployment", "tenant-operator")["containers"][0]["image"]
    assert image == "r.example/op:v1.6.1", image


def check_keycloak_postgres_defaults_unplaced():
    d = render("otterscale", OTTERSCALE, NS, *OTTERSCALE_REQUIRED)
    assert_unplaced(pod(d, "StatefulSet", "otterscale-keycloak-postgres"))


def check_keycloak_postgres_placed():
    d = render("otterscale", OTTERSCALE, NS, *OTTERSCALE_REQUIRED, *placement("keycloakPostgres."))
    assert_placed(pod(d, "StatefulSet", "otterscale-keycloak-postgres"))


if __name__ == "__main__":
    # Fails fast if the chart stops rendering with only the tenant operator's
    # tolerations set, which takes the single-field path through the template.
    r = template("otterscale-agent", AGENT, NS, *AGENT_REQUIRED,
                 "--set-json", f"tenantOperator.tolerations={json.dumps(TOLERATIONS)}")
    if r.returncode != 0:
        sys.exit(f"helm template failed:\n{r.stderr}")
    run([check_agent_defaults_unplaced, check_agent_placed, check_tenant_operator_placed,
         check_tenant_operator_other_docs_unchanged, check_tenant_operator_image_still_rewritten,
         check_keycloak_postgres_defaults_unplaced, check_keycloak_postgres_placed])
