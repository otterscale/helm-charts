"""Runs a script of the otterscale chart as its rendered pod does, with
fake_kcadm.py in place of Keycloak's kcadm.sh."""
import base64
import contextlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading

from fake_kcadm import ADMIN_API_SCOPE, add_client, add_group
from render import container, find, keycloak_realm

FAKE_KCADM = os.path.join(os.path.dirname(__file__), "fake_kcadm.py")


PLUGIN = "otterscale-group-claim-mapper"
MAPPER_TYPES = ("oidc-usermodel-client-role-mapper", PLUGIN, "oidc-hardcoded-claim-mapper")
# Those of a new realm that the scripts ask for, or that write a claim they read.
CLIENT_SCOPES = {"profile": [], ADMIN_API_SCOPE: [], "email": [],
                 "microprofile-jwt": [{"name": "groups", "protocolMapper": "oidc-usermodel-realm-role-mapper",
                                       "config": {"claim.name": "groups"}}]}


def serverinfo(*types):
    return {"protocolMapperTypes": {"openid-connect": [{"id": t} for t in types]}}


def value_of(docs, kind, name, key):
    source = find(docs, kind, name)
    if key in source.get("stringData", {}):
        return source["stringData"][key]
    value = source["data"][key]
    return base64.b64decode(value).decode() if kind == "Secret" else value


def realm_state(docs, release):
    """What Keycloak has after it imported the chart's realm file."""
    realm = keycloak_realm(docs, release)
    state = {"realms/" + realm["realm"]: {"realm": realm["realm"]},
             "admin password": value_of(docs, "Secret", f"{release}-keycloak-admin", "KC_BOOTSTRAP_ADMIN_PASSWORD"),
             "clients": [], "groups": [], "components": [], "directories": {},
             "serverinfo": [serverinfo(*MAPPER_TYPES)],
             "client-scopes": [{"id": f"id-{s}", "name": s, "protocolMappers": m} for s, m in CLIENT_SCOPES.items()]}
    for client in [*realm["clients"], {"clientId": "realm-management"}]:
        add_client(state, client)
    for client, roles in realm["roles"]["client"].items():
        state[f"clients/id-{client}/roles"] = [{"id": f"id-{r['name']}", "name": r["name"]} for r in roles]
    for group in realm["groups"]:
        add_group(state, "groups", group["name"])
    for holder, kind in [(u, "users") for u in realm["users"]] + [(g, "groups") for g in realm["groups"]]:
        for client, roles in holder.get("clientRoles", {}).items():
            path = f"{kind}/id-{holder.get('username', holder.get('name'))}/role-mappings/clients/id-{client}"
            state[path] = [{"id": f"id-{r}", "name": r} for r in roles]
    return state


@contextlib.contextmanager
def http_answers(*statuses):
    """The URL of a server that answers with each status in turn, and then with the last one."""
    statuses = list(statuses)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/auth/realms/master", self.path
            self.send_response(statuses.pop(0) if len(statuses) > 1 else statuses[0])
            self.end_headers()

        def log_message(self, *args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_address[1]}/auth"
        server.shutdown()


def run_script(docs, pod, name, state, lines=None, **env):
    """The exit status and the log of a container's script, its changes, and the realm after them.
    Runs it with other lines in place of the keys of `lines`."""
    c = container(pod, name)
    folder, script = os.path.split(c["command"][-1])
    assert c["command"][:-1] == ["/bin/bash"], c["command"]
    volume = [m["name"] for m in c["volumeMounts"] if m["mountPath"] == folder]
    config = [v["configMap"]["name"] for v in pod["volumes"] if [v["name"]] == volume]
    assert len(config) == 1, pod["volumes"]
    with tempfile.TemporaryDirectory() as tmp:
        def write(name, text):
            with open(os.path.join(tmp, name), "w") as f:
                f.write(text)
            os.chmod(os.path.join(tmp, name), 0o755)
        for key, text in find(docs, "ConfigMap", config[0])["data"].items():
            for line, other in (lines or {}).items() if key == script else ():
                assert text.count(f"\n{line}\n") == 1, line
                text = text.replace(f"\n{line}\n", f"\n{other}\n")
            write(key, text.replace("=/tmp/", f"={tmp}/").replace("/opt/keycloak/bin/kcadm.sh", f"{tmp}/kcadm.sh"))
        with open(FAKE_KCADM) as f:
            write("kcadm.sh", f"#!{sys.executable} -IS\n{f.read()}")
        write("sleep", "#!/bin/sh\n")
        write("realm.json", json.dumps(state))
        write("changes", "")
        full = {"PATH": f"{tmp}:{os.environ['PATH']}"}
        for e in c["env"]:
            if "value" in e:
                full[e["name"]] = e["value"].replace(f"{folder}/", f"{tmp}/")
            else:
                (source, ref), = e["valueFrom"].items()
                kind = {"secretKeyRef": "Secret", "configMapKeyRef": "ConfigMap"}[source]
                full[e["name"]] = value_of(docs, kind, ref["name"], ref["key"])
        full.update(env)
        r = subprocess.run(["bash", "-c", 'SCRIPT_PID=$$ exec bash "$0"', os.path.join(tmp, script)],
                           env=full, capture_output=True, text=True)
        assert not r.stderr, (r.stdout, r.stderr)
        with open(os.path.join(tmp, "changes")) as f:
            changes = f.read().splitlines()
        with open(os.path.join(tmp, "realm.json")) as f:
            state = json.load(f)
    return r.returncode, r.stdout, changes, state
