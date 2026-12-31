"""With trust-manager, the agent chart ships a Bundle that copies the platform's CA
into ConfigMap otterscale-root-ca.crt (key ca.crt) in every namespace."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import find, render, run  # noqa: E402

CHART = os.path.join(os.path.dirname(__file__), "..", "otterscale-agent")
NS = "otterscale-system"
REQUIRED = ["--set", "agent.joinToken=t", "--set", "tenantOperator.harbor.robot.secret=s"]
BUNDLE_API = ["--api-versions", "trust.cert-manager.io/v1alpha1/Bundle"]
NAME = "otterscale-root-ca.crt"


def docs(*extra):
    return render("otterscale-agent", CHART, NS, *REQUIRED, *extra)


def bundles(*extra):
    return [d for d in docs(*extra) if d["kind"] == "Bundle"]


def check_bundle_with_ca_and_api():
    bundle = find(docs("--set", "trustedCA.secretName=otterscale-ca", *BUNDLE_API), "Bundle", NAME)
    assert bundle["apiVersion"] == "trust.cert-manager.io/v1alpha1", bundle["apiVersion"]
    # Bundle is cluster-scoped.
    assert "namespace" not in bundle["metadata"], bundle["metadata"]


def check_source_follows_trusted_ca():
    # Any name but otterscale-ca needs tenantOperator off.
    bundle = find(docs("--set", "trustedCA.secretName=site-ca", "--set", "trustedCA.key=root.pem",
                       "--set", "tenantOperator.enabled=false", *BUNDLE_API), "Bundle", NAME)
    # No namespace: trust-manager reads from its trust namespace only.
    assert bundle["spec"]["sources"] == [{"secret": {"name": "site-ca", "key": "root.pem"}}], bundle["spec"]


def check_target_is_ca_crt_in_every_namespace():
    # No namespaceSelector = every namespace.
    bundle = find(docs("--set", "trustedCA.secretName=otterscale-ca", *BUNDLE_API), "Bundle", NAME)
    assert bundle["spec"]["target"] == {"configMap": {"key": "ca.crt"}}, bundle["spec"]["target"]


def check_no_bundle_without_ca():
    # Empty with a public CA: nothing to copy.
    assert bundles(*BUNDLE_API) == [], "Bundle rendered without trustedCA.secretName"


def check_no_bundle_without_api():
    # Without the CRD the API server would reject the whole release.
    assert bundles("--set", "trustedCA.secretName=otterscale-ca") == [], "Bundle rendered without its API"


if __name__ == "__main__":
    run([check_bundle_with_ca_and_api, check_source_follows_trusted_ca,
         check_target_is_ca_crt_in_every_namespace, check_no_bundle_without_ca,
         check_no_bundle_without_api])
