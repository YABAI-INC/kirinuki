#!/usr/bin/env bash
# Start Kirinuki with the computer and restart it if it stops: ./install-service.sh   (undo: ./install-service.sh --remove)
# On a machine that only does work for a server elsewhere: ./install-service.sh --worker   (needs KIRINUKI_SERVER and KIRINUKI_KEY in data/env)
# Settings such as KIRINUKI_URL go in data/env, one NAME=value per line. See docs/HOSTING.md.
set -e
cd "$(dirname "$0")"
unit="$HOME/.config/systemd/user/kirinuki.service"
if [ "$1" = --remove ]; then
  systemctl --user disable --now kirinuki 2>/dev/null || true
  rm -f "$unit"; systemctl --user daemon-reload
  echo "Removed. Start it by hand with ./run.sh"; exit 0
fi
mkdir -p "$(dirname "$unit")" data
start="$PWD/run.sh"
if [ "$1" = --worker ]; then
  grep -q '^KIRINUKI_SERVER=' data/env 2>/dev/null && grep -q '^KIRINUKI_KEY=' data/env || { echo "Put KIRINUKI_SERVER and KIRINUKI_KEY in data/env first. An admin of the server gets them under Admin, Hardware."; exit 1; }
  chmod 600 data/env
  start="$PWD/python.sh -m kirinuki worker"
fi
cat > "$unit" <<UNIT
[Unit]
Description=Kirinuki
After=network.target
StartLimitIntervalSec=0

[Service]
WorkingDirectory=$PWD
EnvironmentFile=-$PWD/data/env
ExecStart=$start
Restart=on-failure
RestartSec=5
KillMode=mixed
TimeoutStopSec=40

[Install]
WantedBy=default.target
UNIT
if [ "$1" = --only-write ]; then exit 0; fi
systemctl --user daemon-reload
systemctl --user enable --now kirinuki
loginctl enable-linger 2>/dev/null || echo "To start before anybody signs in, run: sudo loginctl enable-linger $USER"
echo "Kirinuki is running and starts by itself. Messages: journalctl --user -u kirinuki"
[ ! -e /dev/dxg ] || echo "In WSL it starts when WSL does. To start WSL with Windows, add  wsl.exe -d $WSL_DISTRO_NAME --exec true  to Task Scheduler, at log on."
