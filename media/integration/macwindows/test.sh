#!/bin/sh
set -eu
unset DISPLAY XAUTHORITY
exec xvfb-run -a -s '-screen 0 1152x720x24 -nolisten tcp -noreset' \
    python3 -B "$(dirname "$0")/check.py" --private-xvfb "$@"
