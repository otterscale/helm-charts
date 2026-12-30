"""An update of a Deployment with a ReadWriteOnce volume does not keep the old pod
until the new one is ready. harbor.updateStrategy in otterscale/values.yaml says
why."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import render, run  # noqa: E402

CHART = os.path.join(os.path.dirname(__file__), "..", "otterscale")
IP = ["-f", os.path.join(CHART, "ci", "ip-auto-values.yaml")]


def deployments_with_rwo_volume():
    docs = render("otterscale", CHART, "otterscale-system", *IP)
    rwo = {
        d["metadata"]["name"] for d in docs
        if d["kind"] == "PersistentVolumeClaim" and d["spec"]["accessModes"] == ["ReadWriteOnce"]
    }
    found = {}
    for d in docs:
        if d["kind"] != "Deployment":
            continue
        volumes = d["spec"]["template"]["spec"].get("volumes") or []
        if rwo & {v.get("persistentVolumeClaim", {}).get("claimName") for v in volumes}:
            found[d["metadata"]["name"]] = d
    assert {"otterscale-harbor-registry", "otterscale-harbor-jobservice"} <= set(found), set(found)
    return found


def check_old_pod_does_not_wait_for_the_new_one():
    for name, d in deployments_with_rwo_volume().items():
        assert d["spec"]["replicas"] == 1, f"{name}: {d['spec']['replicas']} replicas"
        want = {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 0, "maxUnavailable": 1}}
        assert d["spec"]["strategy"] == want, f"{name}: {d['spec']['strategy']}"


run([check_old_pod_does_not_wait_for_the_new_one])
