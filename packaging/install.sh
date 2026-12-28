#!/bin/sh
# Puts Kirinuki in your own folder with an entry in the applications menu. Needs no administrator.
#     ./install.sh             install, or replace an older version
#     ./install.sh --remove    take it away again; your library stays in ~/.local/share/kirinuki
set -e
here="$(cd "$(dirname "$0")" && pwd)"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
to="$data/kirinuki-app"
if [ -x "$to/kirinuki" ]; then "$to/kirinuki" quit || true; fi
if [ "$1" = --remove ]; then
  rm -rf "$to" "$HOME/.local/bin/kirinuki" "$data/applications/kirinuki.desktop" "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/kirinuki.desktop"
  echo "Removed. Your library is still in $data/kirinuki"
  exit
fi
if [ "$here" = "$to" ]; then echo "It is installed already."; exit; fi
[ -x "$here/python/bin/python3" ] || { echo "Run this from the unpacked Kirinuki folder."; exit 1; }
mkdir -p "$data/applications" "$HOME/.local/bin"
rm -rf "$to.new"
cp -a "$here" "$to.new"
rm -rf "$to"
mv "$to.new" "$to"
ln -sf "$to/kirinuki" "$HOME/.local/bin/kirinuki"
cat > "$data/applications/kirinuki.desktop" <<END
[Desktop Entry]
Type=Application
Name=Kirinuki
Comment=Search your own footage
Exec="$to/kirinuki" open
Icon=$to/kirinuki.png
Categories=AudioVideo;Video;
END
echo "Installed. Open Kirinuki from the applications menu, or type: kirinuki"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "For the command, add ~/.local/bin to your PATH, or sign in again." ;; esac
