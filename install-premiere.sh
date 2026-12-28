#!/usr/bin/env bash
# Install the Kirinuki panel in Premiere on this computer, already linked: ./install-premiere.sh NAME
# (Anybody can also download it from the web page, under Settings, Premiere, and link it there.)
#
# The panel is not signed by Adobe's store, so Premiere only loads it when "PlayerDebugMode" is on for your account.
# This script turns that on, which also lets other unsigned panels load. Undo everything with --remove.
set -e
cd "$(dirname "$0")"
ps() { /mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -Command "$1" </dev/null | tr -d '\r'; }
if [ -n "$KIRINUKI_CEP" ]; then base=$KIRINUKI_CEP   # for tests: copy only
elif [ -e /dev/dxg ]; then base=$(wslpath -u "$(ps '[Console]::OutputEncoding=[Text.Encoding]::UTF8; [Environment]::GetFolderPath("ApplicationData")')")/Adobe/CEP/extensions
elif [ "$(uname)" = Darwin ]; then base="$HOME/Library/Application Support/Adobe/CEP/extensions"
else echo "Premiere runs on Windows and macOS only."; exit 1; fi
debug() { # on | off
  [ -z "$KIRINUKI_CEP" ] || return 0
  for v in $(seq 8 16); do  # one setting per panel-system version; newer Premiere reads a newer one
    if [ -e /dev/dxg ]; then
      if [ "$1" = on ]; then ps "if (!(Test-Path HKCU:\\Software\\Adobe\\CSXS.$v)) { New-Item HKCU:\\Software\\Adobe\\CSXS.$v | Out-Null }; Set-ItemProperty HKCU:\\Software\\Adobe\\CSXS.$v PlayerDebugMode 1 -Type String"
      else ps "Remove-ItemProperty HKCU:\\Software\\Adobe\\CSXS.$v PlayerDebugMode -EA 0"; fi
    elif [ "$1" = on ]; then defaults write com.adobe.CSXS.$v PlayerDebugMode 1; else defaults delete com.adobe.CSXS.$v PlayerDebugMode 2>/dev/null || true; fi
  done
}
dst="$base/com.kirinuki.panel"
if [ "$1" = --remove ]; then
  [ ! -f "$dst/host.jsx" ] || rm -r "$dst"
  debug off
  echo "Removed. Restart Premiere."; exit 0
fi
[ -n "$1" ] || { echo "Usage: ./install-premiere.sh NAME   (the name you sign in to Kirinuki with)"; exit 1; }
mkdir -p "$dst/CSXS"
cp premiere/CSXS/manifest.xml "$dst/CSXS/"
cp premiere/index.html premiere/panel.css premiere/panel.js premiere/host.jsx premiere/roots.pem "$dst/"
./python.sh -m kirinuki connect "$1" --panel "$dst"
debug on
echo "Installed. Restart Premiere, then open Window > Extensions > Kirinuki."
