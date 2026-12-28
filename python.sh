#!/usr/bin/env bash
# Run Python from the environment that suits this computer's graphics card: ./python.sh -m kirinuki hardware
# .venv-amd is made by setup-amd.sh and used when an AMD card is present. KIRINUKI_VENV overrides the choice.
here="$(cd "$(dirname "$0")" && pwd)"
export HSA_ENABLE_DXG_DETECTION=1 PATH="$here/.node/bin:$PATH:/opt/rocm/bin"
venv=.venv
if [ -x "$here/.venv-amd/bin/python" ] && { [ ! -x "$here/.venv/bin/python" ] || rocminfo 2>/dev/null | grep -qE 'Name: +gfx'; }; then venv=.venv-amd; fi
cd "$here" && exec "${KIRINUKI_VENV:-$venv}/bin/python" "$@"
