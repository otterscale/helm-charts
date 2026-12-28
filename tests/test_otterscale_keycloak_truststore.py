"""Keycloak loads every file of conf/truststores when it starts. otterscale
mounts a Secret there that the installer may make by hand, for the CA of an
LDAPS server; without the Secret, Keycloak must start as before."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import (  # noqa: E402
    container, find, render, render_otterscale, run,
    OTTERSCALE_CHART as CHART, OTTERSCALE_NAMESPACE as NS, OTTERSCALE_RELEASE as RELEASE,
    OTTERSCALE_REQUIRED as REQUIRED,
)

TRUSTSTORES = "/opt/keycloak/conf/truststores"


def keycloak_truststore_volume(docs, keycloak):
    """The volume mounted where Keycloak looks for CAs."""
    pod = find(docs, "StatefulSet", keycloak)["spec"]["template"]["spec"]
    mounts = [m for m in container(pod, "keycloak")["volumeMounts"] if m["mountPath"] == TRUSTSTORES]
    assert len(mounts) == 1 and mounts[0]["readOnly"] is True and "subPath" not in mounts[0], mounts
    volumes = [v for v in pod["volumes"] if v["name"] == mounts[0]["name"]]
    assert len(volumes) == 1, pod["volumes"]
    return volumes[0]


def check_truststore_secret_is_optional():
    # Without optional the pod waits for the Secret and Keycloak never starts.
    for release, keycloak in ((RELEASE, f"{RELEASE}-keycloak"), ("keycloak-hub", "keycloak-hub")):
        secret = keycloak_truststore_volume(render(release, CHART, NS, *REQUIRED), keycloak)["secret"]
        assert secret == {"secretName": f"{keycloak}-truststore", "optional": True}, secret


def check_chart_does_not_make_the_secret():
    # One the chart rendered would replace the installer's on an upgrade.
    names = [d["metadata"]["name"] for d in render_otterscale() if d["kind"] == "Secret"]
    assert f"{RELEASE}-keycloak-truststore" not in names, names


if __name__ == "__main__":
    run([check_truststore_secret_is_optional, check_chart_does_not_make_the_secret])
