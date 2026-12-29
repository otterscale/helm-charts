import json
import os
import sys

import yaml

sys.path.insert(0, os.path.dirname(__file__))

from render import (  # noqa: E402
    container, find, render, render_otterscale, run, template,
    OTTERSCALE_CHART as CHART, OTTERSCALE_NAMESPACE as NS, OTTERSCALE_RELEASE as RELEASE,
    OTTERSCALE_REQUIRED as REQUIRED,
)

TRUSTSTORES = "/opt/keycloak/conf/truststores"
PROVIDERS = "/opt/keycloak/providers"
THEME = "otterscale-theme.jar"
PLUGIN = "otterscale-group-claim-mapper.jar"


def keycloak_truststore_volume(docs, keycloak):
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
    names = [d["metadata"]["name"] for d in render_otterscale() if d["kind"] == "Secret"]
    assert f"{RELEASE}-keycloak-truststore" not in names, names


def check_values_that_drop_the_truststore_are_refused():
    r = template(RELEASE, CHART, NS, *REQUIRED, "--set-string", "keycloak.extraVolumeMounts=- name: theme")
    assert r.returncode != 0 and "/opt/keycloak/conf/truststores" in r.stderr, r.stderr[:300]


def check_keycloak_gets_the_theme_and_the_plugin():
    pod = find(render_otterscale(), "StatefulSet", f"{RELEASE}-keycloak")["spec"]["template"]["spec"]
    copy = [c for c in pod["initContainers"] if c["name"] == "theme-provider"][0]
    repository, tag = copy["image"].rsplit(":", 1)
    assert repository == "ghcr.io/otterscale/keycloakify", copy["image"]
    assert tuple(int(n) for n in tag.split(".")) >= (1, 3, 0), "an earlier image has no plugin"
    command, *files, folder = copy["command"]
    assert command == "cp" and files == [f"/{THEME}", f"/{PLUGIN}"] and folder.endswith("/"), copy["command"]
    copied = [m["name"] for m in copy["volumeMounts"] if f"{m['mountPath']}/" == folder]
    volume = [v for v in pod["volumes"] if [v["name"]] == copied]
    assert len(volume) == 1 and "emptyDir" in volume[0], (copied, pod["volumes"])
    mounts = {m["mountPath"]: m for m in container(pod, "keycloak")["volumeMounts"]}
    for jar in (THEME, PLUGIN):
        want = {"name": copied[0], "mountPath": f"{PROVIDERS}/{jar}", "subPath": jar, "readOnly": True}
        assert mounts[f"{PROVIDERS}/{jar}"] == want, mounts


def without(entry_of, key):
    """The chart's own list without the entry that entry_of picks, as custom values that replace it."""
    with open(os.path.join(CHART, "values.yaml")) as f:
        entries = yaml.safe_load(yaml.safe_load(f)["keycloak"][key])
    left = [e for e in entries if not entry_of(e)]
    assert len(left) == len(entries) - 1, entries
    return ["--set-json", f"keycloak.{key}={json.dumps(yaml.safe_dump(left))}"]


def check_values_that_drop_the_plugin_are_refused():
    for key, dropped, says in (
            ("extraInitContainers", lambda e: e["name"] == "theme-provider", "ghcr.io/otterscale/keycloakify, 1.3.0"),
            ("extraVolumeMounts", lambda e: PLUGIN in e["mountPath"], f"must mount {PROVIDERS}/{PLUGIN}")):
        r = template(RELEASE, CHART, NS, *REQUIRED, *without(dropped, key))
        assert r.returncode != 0 and f"keycloak.{key}" in r.stderr and says in r.stderr, (key, r.stderr[:500])
        assert "nobody has the access given to a group" in r.stderr, r.stderr[:500]


def check_a_keycloak_outside_the_chart_needs_none_of_it():
    render_otterscale("--set-string", "keycloak.extraVolumeMounts=", "--set-string", "keycloak.extraInitContainers=",
                      "--set", "keycloak.enabled=false")


if __name__ == "__main__":
    run([
        check_truststore_secret_is_optional,
        check_chart_does_not_make_the_secret,
        check_values_that_drop_the_truststore_are_refused,
        check_keycloak_gets_the_theme_and_the_plugin,
        check_values_that_drop_the_plugin_are_refused,
        check_a_keycloak_outside_the_chart_needs_none_of_it,
    ])
