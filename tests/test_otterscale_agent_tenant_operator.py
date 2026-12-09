"""otterscale-agent installs tenant-operator from files/tenant-operator/install.yaml,
the file tenant-operator's `make build-installer` writes. The chart renders every
object in it as generated, except the operator's image, which comes from
tenantOperator.images. The Workspace CRD in it carries the group list: each entry
grants a workspace role to a group, and the API server rejects a malformed list
when it is written."""
import os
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


def groups_schema(d):
    crd = find(d, "CustomResourceDefinition", CRD)
    version = next(v for v in crd["spec"]["versions"] if v["name"] == "v1alpha1")
    return version["schema"]["openAPIV3Schema"]["properties"]["spec"]["properties"]["groups"]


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
    # The group's identity is its subject, as a member's is.
    properties = groups_schema(docs())["items"]["properties"]
    assert sorted(properties) == ["role", "subject"], sorted(properties)
    subject = properties["subject"]
    assert subject["type"] == "string", subject
    assert subject["minLength"] == 1, subject
    assert subject["maxLength"] == 255, subject
    rules = [v["rule"] for v in subject["x-kubernetes-validations"]]
    assert rules == ["self == self.trim()"], rules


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
    run([check_groups_list, check_group_subject, check_group_role,
         check_objects_as_generated, check_image_only_change_to_deployment])
