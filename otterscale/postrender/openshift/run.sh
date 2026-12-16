#!/bin/sh
# helm gives the rendered manifests on stdin and reads the result from stdout.
set -eu
here="${HELM_PLUGIN_DIR:-$(cd "$(dirname "$0")" && pwd)}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cat > "$work/all.yaml"
cp "$here/kustomization.yaml" "$work/kustomization.yaml"
if command -v kubectl >/dev/null 2>&1; then
  exec kubectl kustomize "$work"
elif command -v oc >/dev/null 2>&1; then
  exec oc kustomize "$work"
elif command -v kustomize >/dev/null 2>&1; then
  exec kustomize build "$work"
fi
echo "otterscale-openshift post-renderer: needs kubectl, oc or kustomize in PATH" >&2
exit 1
