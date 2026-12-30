#!/usr/bin/env bash
# Push the packages of chart-releaser to GHCR, each version only once: helm push
# replaces a version that is already there, without a warning.
set -euo pipefail
shopt -s nullglob

registry="oci://ghcr.io/${GITHUB_REPOSITORY_OWNER}/helm-charts"
failed=0
fail() {
  echo "::error::$1"
  failed=1
}

git fetch --tags --quiet
for pkg in .cr-release-packages/*.tgz; do
  tag="$(basename "${pkg}" .tgz)"
  # chart-releaser tags a new version at the commit whose run releases it.
  if ! released_at="$(git rev-parse --quiet --verify "refs/tags/${tag}^{commit}")"; then
    fail "${tag} is not pushed: it has no tag, so chart-releaser did not release it."
    continue
  fi
  name="$(helm show chart "${pkg}" | sed -n 's/^name: //p')"

  if answer="$(helm show chart "${registry}/${name}" --version "${tag#"${name}-"}" 2>&1 >/dev/null)"; then
    if [ "${released_at}" = "${GITHUB_SHA}" ]; then
      echo "${tag} is already on GHCR, from an earlier run of this commit."
    else
      echo "::warning::This build of ${tag} is not pushed: ${released_at} already released the version. Chart changes after that commit need a new version."
    fi
    continue
  fi
  # GHCR answers "denied" for a chart it has never had.
  if [[ "${answer}" != *"not found"* && "${answer}" != *denied* ]]; then
    fail "${tag} is not pushed: cannot tell whether GHCR has it. Rerun this job. ${answer//$'\n'/ }"
    continue
  fi
  if [ "${released_at}" != "${GITHUB_SHA}" ]; then
    fail "${tag} is missing on GHCR, but ${released_at} released it. Rerun Release Charts of that commit (GitHub allows it for 30 days). Chart changes after that commit need a new version. ${answer//$'\n'/ }"
    continue
  fi
  helm push "${pkg}" "${registry}" || fail "${tag} is not pushed: helm push failed. Rerun this job."
done
exit "${failed}"
