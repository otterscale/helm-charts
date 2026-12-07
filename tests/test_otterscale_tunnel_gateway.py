"""tunnel.gateway.enabled serves the mTLS tunnel on the Gateway unopened:
TLS passthrough for a DNS host, TCP for an IP (no SNI to route on)."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from render import find, render, run, template  # noqa: E402

CHART = os.path.join(os.path.dirname(__file__), "..", "otterscale")
NS = "otterscale-system"
IP = ["-f", os.path.join(CHART, "ci", "ip-auto-values.yaml")]
DOMAIN = ["-f", os.path.join(CHART, "ci", "domain-secret-values.yaml")]
ON = ["--set", "tunnel.gateway.enabled=true"]
LISTENERS = "otterscale"
ROUTE = "otterscale-tunnel"
SERVICE = "otterscale-server-tunnel"


def docs(*extra):
    return render("otterscale", CHART, NS, *extra)


def tunnel_listener(d):
    ls = find(d, "ListenerSet", LISTENERS)
    hits = [l for l in ls["spec"]["listeners"] if l["name"] == "tls-tunnel"]
    return hits[0] if hits else None


def routes(d):
    return [x for x in d if x["kind"] in ("TLSRoute", "TCPRoute")]


def fails(*extra):
    r = template("otterscale", CHART, NS, *extra)
    assert r.returncode != 0, "rendered, want a failure"
    return r.stderr


def check_off_by_default():
    d = docs(*IP)
    assert tunnel_listener(d) is None, "tls-tunnel listener without tunnel.gateway.enabled"
    assert routes(d) == [], "tunnel route without tunnel.gateway.enabled"
    assert find(d, "Service", SERVICE)["spec"]["type"] == "NodePort"


def check_ip_host_is_tcp():
    d = docs(*IP, *ON, "--set", "tunnel.externalURL=https://192.0.2.1:8300")
    l = tunnel_listener(d)
    assert l == {
        "name": "tls-tunnel", "protocol": "TCP", "port": 8300,
        "allowedRoutes": {"namespaces": {"from": "Same"}, "kinds": [{"kind": "TCPRoute"}]},
    }, l
    r = find(d, "TCPRoute", ROUTE)
    assert r["apiVersion"] == "gateway.networking.k8s.io/v1", r["apiVersion"]
    assert "hostnames" not in r["spec"], r["spec"]
    assert r["spec"]["parentRefs"] == [{
        "group": "gateway.networking.k8s.io", "kind": "ListenerSet",
        "name": LISTENERS, "sectionName": "tls-tunnel",
    }], r["spec"]["parentRefs"]
    assert r["spec"]["rules"] == [{"backendRefs": [{"name": SERVICE, "port": 8300}]}], r["spec"]["rules"]


def check_dns_host_is_tls_passthrough():
    d = docs(*DOMAIN, *ON, "--set", "tunnel.externalURL=https://tunnel.example.com")
    l = tunnel_listener(d)
    assert l["protocol"] == "TLS", l
    assert l["hostname"] == "tunnel.example.com", l
    # No port in the URL: 443, shared with the HTTPS listeners by SNI.
    assert l["port"] == 443, l
    assert l["tls"] == {"mode": "Passthrough"}, l
    assert l["allowedRoutes"]["kinds"] == [{"kind": "TLSRoute"}], l
    r = find(d, "TLSRoute", ROUTE)
    assert r["spec"]["hostnames"] == ["tunnel.example.com"], r["spec"]
    assert r["spec"]["rules"] == [{"backendRefs": [{"name": SERVICE, "port": 8300}]}], r["spec"]["rules"]


def check_service_type_still_follows_values():
    # gateway.enabled leaves the Service type alone: it is still tunnel.type.
    d = docs(*IP, *ON, "--set", "tunnel.externalURL=https://192.0.2.1:8300")
    assert find(d, "Service", SERVICE)["spec"]["type"] == "NodePort"
    d = docs(*IP, *ON, "--set", "tunnel.externalURL=https://192.0.2.1:8300", "--set", "tunnel.type=ClusterIP")
    svc = find(d, "Service", SERVICE)
    assert svc["spec"]["type"] == "ClusterIP", svc["spec"]
    assert "nodePort" not in svc["spec"]["ports"][0], svc["spec"]["ports"]


def check_ip_on_https_port_fails():
    err = fails(*IP, *ON, "--set", "tunnel.externalURL=https://192.0.2.1")
    assert "needs port 443 to itself" in err, err
    err = fails(*IP, *ON, "--set", "tunnel.externalURL=https://192.0.2.1:8443")
    assert "harbor.externalURL" in err, err


def check_dns_next_to_ip_listener_fails():
    # externalURL is an IP: its listener has no hostname and takes all of 443.
    err = fails(*IP, *ON, "--set", "tunnel.externalURL=https://tunnel.example.com")
    assert "externalURL is an IP" in err, err


def check_dns_same_host_and_port_fails():
    err = fails(*DOMAIN, *ON, "--set", "tunnel.externalURL=https://otterscale.example.com")
    assert "both" in err, err


def check_needs_https():
    err = fails(*IP, *ON, "--set", "tunnel.externalURL=tcp://192.0.2.1:8300")
    assert "must start with https://" in err, err


if __name__ == "__main__":
    run([
        check_off_by_default,
        check_ip_host_is_tcp,
        check_dns_host_is_tls_passthrough,
        check_service_type_still_follows_values,
        check_ip_on_https_port_fails,
        check_dns_next_to_ip_listener_fails,
        check_dns_same_host_and_port_fails,
        check_needs_https,
    ])
