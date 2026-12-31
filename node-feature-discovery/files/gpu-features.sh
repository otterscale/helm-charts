#!/bin/sh
# Prints labels for NVIDIA GPUs (PCI vendor 0x10de), for NFD's local source:
#   otterscale.io/gpu-count=<total>
#   otterscale.io/gpu=true                      (only with at least one GPU)
#   otterscale.io/gpu-pci-<device_id>=<count>   (one per device ID)
# POSIX sh, for Alpine. SYS_ROOT = the host's sysfs mount.

set -eu

SYS_ROOT="${SYS_ROOT:-/sys}"
PCI_DIR="${SYS_ROOT}/bus/pci/devices"

if [ ! -d "${PCI_DIR}" ]; then
  echo "otterscale.io/gpu-count=0"
  exit 0
fi

TMP_IDS=""
total=0

for dev in "${PCI_DIR}"/*/; do
  vendor_file="${dev}vendor"
  [ -r "${vendor_file}" ] || continue
  vendor="$(cat "${vendor_file}" 2>/dev/null || true)"
  [ "${vendor}" = "0x10de" ] || continue

  class_file="${dev}class"
  class="$(cat "${class_file}" 2>/dev/null || true)"
  # 0x03xxxx = display controller
  case "${class}" in
    0x03*) ;;
    *) continue ;;
  esac

  device_file="${dev}device"
  [ -r "${device_file}" ] || continue
  device="$(cat "${device_file}" 2>/dev/null || true)"
  [ -n "${device}" ] || continue

  # "0x2684" -> "2684"
  did="$(printf '%s' "${device#0x}" | tr 'A-F' 'a-f')"
  [ -n "${did}" ] || continue

  TMP_IDS="${TMP_IDS}${did}
"
  total=$((total + 1))
done

echo "otterscale.io/gpu-count=${total}"

[ "${total}" -gt 0 ] || exit 0

echo "otterscale.io/gpu=true"

printf '%s' "${TMP_IDS}" | grep -v '^$' | sort | uniq -c | while read -r count did; do
  [ -n "${did}" ] || continue
  echo "otterscale.io/gpu-pci-${did}=${count}"
done
