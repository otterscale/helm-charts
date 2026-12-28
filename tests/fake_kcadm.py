"""Stands in for the kcadm.sh of Keycloak 26.8.2 when a test runs a script of the
otterscale chart.

It keeps the realm in realm.json next to it, a map of each Admin API path to what
Keycloak has there, and appends each change to the file changes. Its output has
the form that kcadm.sh's OutputUtil and FilterUtil give it. An id is the name with
"id-" in front. A sync names a group by the attribute that the mapper gives, or by
cn, Keycloak's default. It answers 403 to a request that starts with $REFUSE, and
to the first one that starts with $REFUSE_ONCE, leaves one that starts with $HANG
waiting, and sends SIGTERM to the script on one that starts with $STOP.
"""
import json
import os
import re
import signal
import sys
import time

AUTHZ = "clients/id-admin-permissions/authz/resource-server"
ADMIN_API_SCOPE = "kc-admin-api"
HANG_SECONDS = 60


def options(args):
    words, opts = [], {}
    args = iter(args)
    for a in args:
        if a in ("-i", "-o", "--merge", "--no-merge", "--noquotes"):
            opts[a] = True
        elif a.startswith("-"):
            opts.setdefault(a, []).append(next(args))
        else:
            words.append(a)
    return words, opts


def fields_of(spec):
    """a(b,c),d as {"a": {"b": {}, "c": {}}, "d": {}}."""
    levels, name = [{}], ""
    for c in spec + ",":
        if c not in "(),":
            name += c
            continue
        if name:
            child = levels[-1][name] = {}
        name = ""
        if c == "(":
            levels.append(child)
        elif c == ")":
            levels.pop()
    return levels[0]


def keep(node, fields):
    if isinstance(node, list):
        return [keep(i, fields) for i in node]
    if isinstance(node, dict):
        return {k: keep(v, fields.get(k, {})) for k, v in node.items() if k in fields or "*" in fields}
    return node


def csv(node, fields, bare):
    if node is None:
        return [""]
    if isinstance(node, dict):
        return [v for f, child in fields.items() for v in csv(node.get(f), child, bare)]
    if isinstance(node, list):
        return [v for i in node for v in csv(i, fields, bare)]
    return [node if bare and isinstance(node, str) else json.dumps(node)]


def printed(node, indent=""):
    """JSON with a field on each line, and a list on one."""
    if isinstance(node, dict) and node:
        fields = [f"{indent}  {json.dumps(k)} : {printed(v, indent + '  ')}" for k, v in node.items()]
        return "{\n" + ",\n".join(fields) + f"\n{indent}}}"
    if isinstance(node, list) and node:
        return "[ " + ", ".join(printed(i, indent) for i in node) + " ]"
    return {"{}": "{ }", "[]": "[ ]"}.get(json.dumps(node), json.dumps(node))


def add_client(state, client):
    client = dict(client)
    path = f"clients/id-{client['clientId']}"
    for kind in ("default", "optional"):
        scopes = client.pop(f"{kind}ClientScopes", [])
        state[f"{path}/{kind}-client-scopes"] = [{"id": f"id-{s}", "name": s} for s in scopes]
    state[f"{path}/protocol-mappers/models"] = [
        {"id": f"id-{m['name']}", **m} for m in client.pop("protocolMappers", [])]
    state[f"{path}/roles"] = []
    if client.get("serviceAccountsEnabled"):
        state[f"{path}/service-account-user"] = {"id": f"id-service-account-{client['clientId']}"}
    state["clients"].append({"id": f"id-{client['clientId']}", **client})


def add_group(state, path, name):
    group = {"id": f"id-{name}", "name": name, "path": f"/{name}", "subGroupCount": 0, "attributes": {}}
    state.setdefault(path, []).append(group)


def names(state, path):
    return [i["name"] for i in state.get(path, [])]


def item(state, path):
    if path in state:
        return state[path]
    collection, _, key = path.rpartition("/")
    for i in state.get(collection, []):
        if key == i["id"] or collection.endswith("/roles") and key == i["name"]:
            return i
    sys.exit(f"Resource not found for url: {path}")


def set_field(body, setting):
    key, _, value = setting.partition("=")
    *parents, last = [quoted or bare for quoted, bare in re.findall(r'"([^"]+)"|([^."]+)', key)]
    for parent in parents:
        body = body.setdefault(parent, {})
    body[last] = json.loads(value) if value[:1] in ("[", "{") else value


def body_of(opts):
    body = {}
    if "-f" in opts:
        body = json.load(sys.stdin if opts["-f"] == ["-"] else open(opts["-f"][0]))
    if "-b" in opts:
        body = json.loads(opts["-b"][0])
    for setting in opts.get("-s", []):
        set_field(body, setting)
    return body


def log_in(state, opts):
    if "--user" in opts:
        who = "admin"
        if os.environ.get("KC_CLI_PASSWORD") != state["admin password"]:
            sys.exit("Invalid user credentials [invalid_grant]")
    else:
        who = opts["--client"][0]
        secrets = [c.get("secret") for c in state["clients"] if c["clientId"] == who]
        if secrets != [os.environ["KC_CLI_CLIENT_SECRET"]]:
            sys.exit("Invalid client or Invalid client credentials [unauthorized_client]")
    with open(opts["--config"][0], "w") as f:
        f.write(who)


def check_access(state, opts, verb, path):
    with open(opts["--config"][0]) as f:
        who = f.read()
    if who == "admin":
        return
    if ADMIN_API_SCOPE not in names(state, f"clients/id-{who}/default-client-scopes"):
        sys.exit("HTTP 401 Unauthorized")
    held = names(state, f"users/id-service-account-{who}/role-mappings/clients/id-realm-management")
    if path.startswith("clients") and "manage-clients" not in held:
        sys.exit("HTTP 403 Forbidden")
    admin_permissions = [v["adminPermissionsEnabled"] for k, v in state.items() if k.startswith("realms/")]
    if verb == "add-roles" and opts["--cclientid"] == ["realm-management"] and admin_permissions == ["true"]:
        sys.exit("HTTP 403 Forbidden")


def get(state, path, query):
    if "/role-mappings/" in path or path.endswith("/children"):
        found = state.get(path.replace("/composite", ""), [])
    else:
        found = item(state, path)
    if not isinstance(found, list):
        return found
    for key, field in (("clientId", "clientId"), ("parent", "parentId"), ("type", "providerType"), ("search", "name")):
        if key in query:
            found = [i for i in found if i[field] == query[key]]
    if "name" in query:
        part = path == f"{AUTHZ}/policy"
        found = [i for i in found if i["name"] == query["name"] or part and query["name"] in i["name"]]
    if path == "groups" and query.get("briefRepresentation") != "false":
        found = [{k: v for k, v in g.items() if k != "attributes"} for g in found]
    return found[:int(query.get("max", 10 if path.endswith("/children") else len(found)))]


def put_policy(state, policy):
    for field, link in (("policies", "associatedPolicies"), ("resources", "resources"), ("scopes", "scopes")):
        state[f"{AUTHZ}/policy/{policy['id']}/{link}"] = [{"name": n} for n in policy.pop(field, [])]


def sync(state, path):
    _, directory, _, mapper, action = path.split("/")
    assert action == "sync?direction=fedToKeycloak", action
    directory, config = state["directories"][directory], item(state, f"components/{mapper}")["config"]
    if directory["sync"] is None:
        sys.exit("UnknownError")
    parents = [g["id"] for g in state["groups"] if [g["path"]] == config.get("groups.path")]
    path = f"groups/{parents[0]}/children" if parents else "groups"
    named_by = config.get("group.name.ldap.attribute", ["cn"])[0].lower()
    for name in [group[named_by] for group in directory["groups"]]:
        if name not in names(state, path):
            add_group(state, path, name)
    return directory["sync"]


def create(state, path, body):
    if path == "clients":
        add_client(state, body)
        return f"id-{body['clientId']}"
    if path == "groups":
        if body["name"] in names(state, path):
            sys.exit("HTTP 409 Conflict")
        add_group(state, path, body["name"])
        return f"id-{body['name']}"
    if path == "components":
        body = {"config": {}, **body}
    elif path.endswith("/protocol-mappers/models"):
        body = {"consentRequired": False, **body}
    elif path.startswith(AUTHZ):
        path, _, kind = path.rpartition("/")
        body = {"type": kind, **body}
    body = {"id": f"id-{body['name']}", **body}
    if path.startswith(AUTHZ):
        put_policy(state, body)
    state.setdefault(path, []).append(body)
    return body["id"]


def update(state, path, opts):
    scope = re.fullmatch(r"(clients/[^/]+)/default-client-scopes/id-(.+)", path)
    if scope:
        # Keycloak answers success and changes nothing when the client has the
        # scope as an optional one.
        if scope[2] not in names(state, f"{scope[1]}/optional-client-scopes"):
            state[f"{scope[1]}/default-client-scopes"].append({"id": f"id-{scope[2]}", "name": scope[2]})
        return
    found, body = item(state, path), body_of(opts)
    body.pop("defaultClientScopes", None)
    for key, value in body.items():
        if isinstance(value, dict):
            found.setdefault(key, {}).update(value)
        else:
            found[key] = value
    for key in opts.get("-d", []):
        parent, _, last = key.rpartition(".")
        del found[parent][last]
    if path.startswith(AUTHZ):
        put_policy(state, found)
    if body.get("adminPermissionsEnabled") == "true" and f"{AUTHZ}/policy" not in state:
        add_client(state, {"clientId": "admin-permissions"})
        state[f"{AUTHZ}/policy"] = []


def add_roles(state, opts):
    kind, holder = ("users", opts["--uid"][0]) if "--uid" in opts else ("groups", opts["--gid"][0])
    client = f"id-{opts['--cclientid'][0]}"
    held = state.setdefault(f"{kind}/{holder}/role-mappings/clients/{client}", [])
    held += [{"id": f"id-{r}", "name": r} for r in opts["--rolename"] if r not in [h["name"] for h in held]]


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    words, opts = options(sys.argv[1:])
    told = [k for k in ("REFUSE", "REFUSE_ONCE", "HANG", "STOP")
            if k in os.environ and " ".join(words).startswith(os.environ[k])]
    if "HANG" in told:
        time.sleep(HANG_SECONDS)
    if "STOP" in told:
        os.kill(int(os.environ["SCRIPT_PID"]), signal.SIGTERM)
    if "REFUSE_ONCE" in told and not os.path.exists(f"{here}/refused"):
        open(f"{here}/refused", "w").close()
        sys.exit("HTTP 403 Forbidden")
    if "REFUSE" in told:
        sys.exit("HTTP 403 Forbidden")
    with open(f"{here}/realm.json") as f:
        state = json.load(f)
    if words == ["config", "credentials"]:
        return log_in(state, opts)
    verb, path = words[0], words[1] if len(words) > 1 else ""
    check_access(state, opts, verb, path)
    # An authorization policy, or a permission, which Keycloak keeps as a policy
    # too, is read by its type and id.
    path = re.sub(rf"^{AUTHZ}/(policy|permission)(/(role|user|aggregate|scope)(?=/|$))?",
                  rf"{AUTHZ}/policy" + (r"\2" if verb == "create" else ""), path)
    out = None
    if verb == "get":
        out = get(state, path, dict(q.split("=", 1) for q in opts.get("-q", [])))
    elif "/sync?" in path:
        out = sync(state, path)
    elif verb == "create":
        created = create(state, path, body_of(opts))
        if "-i" in opts:
            print(created)
    elif verb == "update":
        update(state, path, opts)
    elif verb == "add-roles":
        add_roles(state, opts)
    elif verb == "delete":
        state[path.rpartition("/")[0]].remove(item(state, path))
        for below in [p for p in state if p.startswith(f"{path}/")]:
            del state[below]
    if out is None:
        shown = ("--uid", "--gid", "--cclientid", "--rolename", "-s", "-d")
        settings = [f"{o} {v}" for o in shown for v in opts.get(o, [])]
        with open(f"{here}/changes", "a") as f:
            f.write(" ".join([*words, *settings]) + "\n")
    else:
        fields = fields_of(opts["--fields"][0])
        if opts.get("--format") == ["csv"]:
            for row in out if isinstance(out, list) else [out]:
                print(",".join(csv(row, fields, "--noquotes" in opts)))
        else:
            print(printed(keep(out, fields)))
    with open(f"{here}/realm.json", "w") as f:
        json.dump(state, f)


if __name__ == "__main__":
    main()
