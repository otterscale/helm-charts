#!/bin/sh
# Prints otterscale.io/aidaptiv=true for NFD's local source when the host has
# the LVM volume group vg_aidaptiv, active or not. POSIX sh, for Alpine.
# vgs must run on the host: via nsenter from a privileged hostPID pod, or
# directly with sudo.

set -eu

VG="vg_aidaptiv"

vg_names() {
  if command -v nsenter >/dev/null 2>&1 && nsenter -t 1 -m -- vgs --version >/dev/null 2>&1; then
    nsenter -t 1 -m -- vgs --noheadings -o vg_name 2>/dev/null
  elif command -v vgs >/dev/null 2>&1; then
    vgs --noheadings -o vg_name 2>/dev/null
  fi
}

if vg_names | grep -Fqw "$VG"; then
  echo "otterscale.io/aidaptiv=true"
fi
