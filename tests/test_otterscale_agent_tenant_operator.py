import os
import re
import sys

import yaml

sys.path.insert(0, os.path.dirname(__file__))

from render import container, find, render, run  # noqa: E402

TESTS = os.path.dirname(__file__)
CHART = os.path.join(TESTS, "..", "otterscale-agent")
INSTALL = os.path.join(CHART, "files", "tenant-operator", "install.yaml")
RELEASE = "otterscale-agent"
NS = "otterscale-system"
REQUIRED = ["--set", "agent.joinToken=t", "--set", "tenantOperator.harbor.robot.secret=s"]
CRD = "workspaces.tenant.otterscale.io"
IMAGE = "registry.example.com/tenant-operator:v9.9.9"


def docs(*extra):
    return render(RELEASE, CHART, NS, *REQUIRED, *extra)


def generated():
    with open(INSTALL) as f:
        return [d for d in yaml.safe_load_all(f) if d]


def key(d):
    return d["kind"], d["metadata"]["name"]


def workspace_schema(d):
    crd = find(d, "CustomResourceDefinition", CRD)
    version = next(v for v in crd["spec"]["versions"] if v["name"] == "v1alpha1")
    return version["schema"]["openAPIV3Schema"]["properties"]["spec"]["properties"]


def groups_schema(d):
    return workspace_schema(d)["groups"]


def rules(schema):
    return [v["rule"] for v in schema["x-kubernetes-validations"]]


def check_groups_list():
    groups = groups_schema(docs())
    assert groups["type"] == "array", groups
    # A list-map keyed by subject: the API server rejects a subject listed twice.
    assert groups["x-kubernetes-list-type"] == "map", groups
    assert groups["x-kubernetes-list-map-keys"] == ["subject"], groups
    # Without a bound the API server estimates the CEL rule below too costly
    # and refuses the CRD.
    assert groups["maxItems"] == 256, groups
    assert groups["items"]["required"] == ["role", "subject"], groups["items"]


def check_group_subject():
    properties = groups_schema(docs())["items"]["properties"]
    assert sorted(properties) == ["name", "role", "subject"], sorted(properties)
    # Nothing but this rule keeps a name out, which RBAC and Harbor would take
    # for another group: the operator uses the subject as it is.
    subject = properties["subject"]
    assert subject["type"] == "string", subject
    pattern, = re.fullmatch(r"self\.matches\('(.+)'\)", *rules(subject)).groups()
    assert re.search(pattern, "3f2b8c1e-7a4d-4e9b-9c65-0d1e2f3a4b5c"), pattern
    for name in ("ops-team", "oidc:3f2b8c1e-7a4d-4e9b-9c65-0d1e2f3a4b5c", "3F2B8C1E-7A4D-4E9B-9C65-0D1E2F3A4B5C",
                 "system:authenticated", ""):
        assert not re.search(pattern, name), (pattern, name)


def check_group_display_name():
    members = workspace_schema(docs())["members"]["items"]["properties"]
    name = groups_schema(docs())["items"]["properties"]["name"]
    assert {k: v for k, v in name.items() if k != "description"} == {
        k: v for k, v in members["name"].items() if k != "description"}, (name, members["name"])


def check_group_role():
    role = groups_schema(docs())["items"]["properties"]["role"]
    assert role["enum"] == ["admin", "edit", "view"], role


def check_objects_as_generated():
    want = {key(d): d for d in generated()}
    got = {key(d): d for d in docs() if key(d) in want}
    assert got.keys() == want.keys(), sorted(want.keys() - got.keys())
    for k, d in want.items():
        if k == ("Deployment", "tenant-operator"):
            continue
        assert got[k] == d, f"{k} differs from install.yaml"


def check_image_only_change_to_deployment():
    want = find(generated(), "Deployment", "tenant-operator")
    repo, tag = IMAGE.rsplit(":", 1)
    got = find(docs("--set", f"tenantOperator.images.tenantOperator.repository={repo}",
                    "--set", f"tenantOperator.images.tenantOperator.tag={tag}"),
               "Deployment", "tenant-operator")
    assert container(got["spec"]["template"]["spec"], "manager")["image"] == IMAGE, got
    container(want["spec"]["template"]["spec"], "manager")["image"] = IMAGE
    assert got == want, "the Deployment differs from install.yaml beyond its image"


if __name__ == "__main__":
    run([check_groups_list, check_group_subject, check_group_display_name, check_group_role,
         check_objects_as_generated, check_image_only_change_to_deployment])
