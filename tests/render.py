"""Shared helpers for chart render tests: `helm template`, then look objects up."""
import json
import os
import subprocess
import sys

import yaml

# The otterscale chart, its default release and namespace, and the values it
# does not render without.
OTTERSCALE_CHART = os.path.join(os.path.dirname(__file__), "..", "otterscale")
OTTERSCALE_RELEASE = "otterscale"
OTTERSCALE_NAMESPACE = "otterscale-system"
OTTERSCALE_REQUIRED = [
    "--set", "externalURL=https://otterscale.example.com",
    "--set", "harbor.externalURL=https://harbor.example.com",
    "--set", "tunnel.externalURL=https://192.0.2.1:30300",
]
# The Keycloak clients the otterscale chart seeds, by their default client IDs.
OTTERSCALE_DASHBOARD_CLIENT = "otterscale-dashboard"
OTTERSCALE_HARBOR_CLIENT = "otterscale-harbor"


def template(release, chart, namespace, *extra):
    """Run `helm template` and return the CompletedProcess, failed or not."""
    return subprocess.run(
        ["helm", "template", release, chart, "-n", namespace, *extra],
        capture_output=True, text=True,
    )


def render(release, chart, namespace, *extra):
    r = template(release, chart, namespace, *extra)
    if r.returncode != 0:
        sys.exit(f"helm template {chart} failed:\n{r.stderr}")
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def render_otterscale(*extra):
    """The otterscale chart as OTTERSCALE_RELEASE in OTTERSCALE_NAMESPACE."""
    return render(OTTERSCALE_RELEASE, OTTERSCALE_CHART, OTTERSCALE_NAMESPACE, *OTTERSCALE_REQUIRED, *extra)


def find(docs, kind, name):
    hits = [d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name]
    assert len(hits) == 1, f"want exactly one {kind}/{name}, got {len(hits)}"
    return hits[0]


def keycloak_realm(docs, release):
    """The Keycloak realm the otterscale chart seeds, from its Secret."""
    secret = find(docs, "Secret", f"{release}-keycloak-realm")
    return json.loads(secret["stringData"]["otterscale-realm.json"])


def keycloak_client(realm, client_id):
    hits = [c for c in realm["clients"] if c["clientId"] == client_id]
    assert len(hits) == 1, f"want exactly one client {client_id}, got {len(hits)}"
    return hits[0]


def container(pod_spec, name):
    hits = [c for c in pod_spec["containers"] if c["name"] == name]
    assert len(hits) == 1, f"want exactly one container {name}, got {len(hits)}"
    return hits[0]


def run(checks):
    failed = 0
    for check in checks:
        try:
            check()
            print(f"PASS  {check.__name__}")
        except (AssertionError, KeyError, TypeError) as e:
            failed += 1
            print(f"FAIL  {check.__name__}: {e!r}")
    sys.exit(1 if failed else 0)
