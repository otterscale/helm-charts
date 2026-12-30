"""release.yml pushes a chart version to GHCR once. A merge without a version bump,
or a rerun, does not replace the version that is there. The script runs against a
real git repo and real packages; only the registry side of helm is a stand-in, with
shortened versions of the errors that helm prints."""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))

from render import run  # noqa: E402

SCRIPT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".github", "scripts", "push-charts.sh"))
REGISTRY = "ghcr.io/o/helm-charts"
PRESENT = ""
NO_VERSION = 'Error: failed to perform "FetchReference" on source: ghcr.io/o/helm-charts/a:1.0.0: not found'
NO_CHART = "Error: GET https://ghcr.io/token: response status code 403: denied: requested access to the resource is denied"
UNREACHABLE = "Error: Get https://ghcr.io/v2/o/helm-charts/a/manifests/1.0.0: dial tcp: connect: connection refused"
HELM = """#!/bin/sh
case "$1 $3" in
  push*) echo "$(basename "$2") $3" >> "$FAKE/pushed"; ! grep -qx "$(basename "$2")" "$FAKE/push-fails" ;;
  "show oci://"*) answer="$(cat "$FAKE/ghcr/${3#oci://}@$5" 2>/dev/null || echo "$NO_CHART")"; [ -z "$answer" ] || { echo "$answer" >&2; exit 1; } ;;
  *) exec "$REAL_HELM" "$@" ;;
esac
"""


def push(charts, push_fails=()):
    """charts: {package: (commit its tag is at: "old", "new" or None, answer of GHCR)}.
    Returns the packages it tried to push, the exit code and the output of a run at "new"."""
    with tempfile.TemporaryDirectory() as tmp:
        repo, fake, origin = (os.path.join(tmp, d) for d in ("repo", "fake", "origin"))
        ghcr = os.path.join(fake, "ghcr", REGISTRY)
        os.makedirs(ghcr)
        env = {**os.environ, "FAKE": fake, "NO_CHART": NO_CHART, "REAL_HELM": shutil.which("helm"), "GITHUB_REPOSITORY_OWNER": "o"}

        def git(*args):
            cmd = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *args]
            return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

        subprocess.run(["git", "init", "-q", "--bare", origin], check=True)
        subprocess.run(["git", "init", "-q", repo], check=True)
        git("remote", "add", "origin", origin)
        commits = {}
        for when in ("old", "new"):
            git("commit", "-q", "--allow-empty", "-m", when)
            commits[when] = git("rev-parse", "HEAD")
        for package, (tagged_at, answer) in charts.items():
            name, version = package.rsplit("-", 1)
            chart = os.path.join(tmp, package, name)
            os.makedirs(chart)
            with open(os.path.join(chart, "Chart.yaml"), "w") as f:
                f.write(f"apiVersion: v2\nname: {name}\nversion: {version}\n")
            subprocess.run(["helm", "package", chart, "-d", os.path.join(repo, ".cr-release-packages")],
                           check=True, capture_output=True)
            with open(os.path.join(ghcr, f"{name}@{version}"), "w") as f:
                f.write(answer)
            if tagged_at:
                # chart-releaser makes the tag on GitHub, not in the checkout.
                git("push", "-q", "origin", f"{commits[tagged_at]}:refs/tags/{package}")
        with open(os.path.join(fake, "push-fails"), "w") as f:
            f.writelines(f"{p}.tgz\n" for p in push_fails)
        with open(os.path.join(fake, "helm"), "w") as f:
            f.write(HELM)
        os.chmod(os.path.join(fake, "helm"), 0o755)
        env.update(PATH=fake + os.pathsep + env["PATH"], GITHUB_SHA=commits["new"])
        done = subprocess.run([SCRIPT], cwd=repo, env=env, capture_output=True, text=True)
        pushed = []
        if os.path.exists(os.path.join(fake, "pushed")):
            with open(os.path.join(fake, "pushed")) as f:
                for line in f:
                    package, registry = line.split()
                    assert registry == f"oci://{REGISTRY}", registry
                    pushed.append(package.removesuffix(".tgz"))
        return pushed, done.returncode, done.stdout + done.stderr


def expect(got, pushed, ok, text=""):
    assert got[0] == pushed and (got[1] == 0) == ok and text in got[2], got


def check_new_version_is_pushed():
    expect(push({"a-1.0.0": ("new", NO_VERSION)}), ["a-1.0.0"], True)


def check_first_version_of_a_chart_is_pushed():
    expect(push({"a-1.0.0": ("new", NO_CHART)}), ["a-1.0.0"], True)


def check_no_bump_keeps_the_published_version_and_warns():
    expect(push({"a-1.0.0": ("old", PRESENT)}), [], True, "::warning::This build of a-1.0.0 is not pushed")


def check_rerun_keeps_the_published_version():
    for package in ("a-1.0.0", "b-agent-1.0.0"):
        got = push({package: ("new", PRESENT)})
        expect(got, [], True)
        assert "::warning::" not in got[2], got


def check_unclear_answer_fails_without_a_push():
    for tagged_at in ("new", "old"):
        got = push({"a-1.0.0": (tagged_at, UNREACHABLE)})
        expect(got, [], False, "::error::a-1.0.0 is not pushed: cannot tell")


def check_version_that_never_reached_ghcr_fails():
    expect(push({"a-1.0.0": ("old", NO_VERSION)}), [], False, "::error::a-1.0.0 is missing on GHCR")


def check_package_without_a_tag_fails():
    expect(push({"a-1.0.0": (None, NO_VERSION)}), [], False, "::error::a-1.0.0 is not pushed: it has no tag")


def check_one_chart_does_not_stop_the_others():
    charts = {"a-1.0.0": ("new", UNREACHABLE), "b-1.0.0": ("old", PRESENT), "b-agent-1.0.0": ("new", NO_VERSION)}
    expect(push(charts), ["b-agent-1.0.0"], False)


def check_failed_push_fails_the_run_after_the_others():
    charts = {"a-1.0.0": ("new", NO_VERSION), "b-1.0.0": ("new", NO_VERSION)}
    expect(push(charts, push_fails=["a-1.0.0"]), ["a-1.0.0", "b-1.0.0"], False, "::error::a-1.0.0 is not pushed")


def check_nothing_packaged_is_fine():
    expect(push({}), [], True)


run([v for k, v in list(globals().items()) if k.startswith("check_")])
