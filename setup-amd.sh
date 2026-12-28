#!/usr/bin/env bash
# Prepare Kirinuki for an AMD card. Run it after the driver and ROCm steps in docs/AMD.md.
# It only adds .venv-amd; the NVIDIA setup in .venv stays as it is, so you can switch back.
set -e
cd "$(dirname "$0")"
say() { printf '%s\n' "$*"; }
if [ -e /dev/dxg ]; then
  build=$(/mnt/c/Windows/System32/cmd.exe /c ver 2>/dev/null | grep -oE '10\.0\.[0-9]+' | cut -d. -f3 || true)
  if [ -n "$build" ] && [ "$build" -lt 22000 ]; then
    say "Warning: this is Windows 10. AMD lists only Windows 11 for running AI work inside WSL, so the next check may fail."
  fi
  command -v ffmpeg.exe >/dev/null || [ -f /mnt/c/ffmpeg/bin/ffmpeg.exe ] ||
    say "Warning: no Windows ffmpeg found. Video decoding will use the processor. See docs/AMD.md, step 4."
fi
export HSA_ENABLE_DXG_DETECTION=1 PATH="$PATH:/opt/rocm/bin"
if ! command -v rocminfo >/dev/null; then say "ROCm is not installed. Follow docs/AMD.md, step 3, then run this again."; exit 1; fi
if ! rocminfo 2>/dev/null | grep -qE 'Name: +gfx'; then say "ROCm is installed but sees no AMD card. See docs/AMD.md, step 3."; exit 1; fi
[ -d .venv-amd ] || python3 -m venv .venv-amd
.venv-amd/bin/pip install -r requirements-amd.txt
.venv-amd/bin/python - <<'P'
import sys, torch
if not torch.cuda.is_available():
    sys.exit("PyTorch installed but cannot use the card. See the troubleshooting list in docs/AMD.md.")
x = torch.randn(2048, 2048, device="cuda", dtype=torch.float16)
assert torch.isfinite((x @ x).float()).all()
print("PyTorch works on", torch.cuda.get_device_name(0))
P
.venv-amd/bin/python -m kirinuki hardware
say "" "Done. Start with ./run.sh as usual."
