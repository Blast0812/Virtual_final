#!/usr/bin/env bash
# Build the two RQ2 base images from the same Ubuntu release and the same init script:
#   rq2-base     container image
#   rq2-base-vm  VM image
# Every trial starts a fresh instance from one of these, so no state carries over.
set -euo pipefail

BASE=${BASE:-images:ubuntu/24.04}
HERE=$(cd "$(dirname "$0")" && pwd)

build() {
  local kind=$1 alias=$2
  local name="rq2-build-$kind"
  local flags=()
  [ "$kind" = vm ] && flags=(--vm)
  incus delete --force "$name" 2>/dev/null || true
  incus launch "$BASE" "$name" "${flags[@]}"
  for _ in $(seq 120); do incus exec "$name" -- true 2>/dev/null && break; sleep 2; done
  incus exec "$name" -- bash -s < "$HERE/guest_init.sh"
  incus stop "$name"
  incus image delete "$alias" 2>/dev/null || true
  incus publish "$name" --alias "$alias"
  incus delete "$name"
}

build ct rq2-base
build vm rq2-base-vm
incus image list rq2-base
