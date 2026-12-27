#!/usr/bin/env bash
# Run under Ubuntu 24.04 amd64 with the private, previously staged lab inputs.
set -euo pipefail
umask 077
here=$(dirname "$(realpath "$0")")
exec python3 -B "$here/build.py" "${1:?Pass a new .cpio.gz path}"
