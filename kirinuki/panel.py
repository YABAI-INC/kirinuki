"""The Premiere panel as something people can download and install by double-clicking."""
import io
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

from . import config, system

FOLDER, NAME = config.ROOT / "premiere", "com.kirinuki.panel"
FILES = ("CSXS/manifest.xml", "index.html", "panel.css", "panel.js", "host.jsx", "roots.pem")
VERSIONS = range(8, 17)  # one setting per version of Adobe's panel system; newer Premieres read a newer one

WINDOWS = r"""@echo off
setlocal
title Kirinuki for Premiere Pro
set "TO=%APPDATA%\Adobe\CEP\extensions\{name}"
if not exist "%~dp0{name}\index.html" (
  echo Extract the whole zip file first, then run this again from the extracted folder.
  pause & exit /b 1
)
if exist "%TO%" rmdir /s /q "%TO%"
xcopy /e /i /q /y "%~dp0{name}" "%TO%" >nul || (echo The panel could not be copied to "%TO%". & pause & exit /b 1)
rem Premiere loads panels that did not come from Adobe's store only when this setting is on.
for %%v in ({versions}) do reg add "HKCU\Software\Adobe\CSXS.%%v" /v PlayerDebugMode /t REG_SZ /d 1 /f >nul
echo.
echo   Installed. Restart Premiere Pro, then open  Window ^> Extensions ^> Kirinuki  and press Connect.
echo.
pause
"""
WINDOWS_OFF = r"""@echo off
setlocal
title Remove Kirinuki from Premiere Pro
set "TO=%APPDATA%\Adobe\CEP\extensions\{name}"
if exist "%TO%" rmdir /s /q "%TO%"
echo.
echo   Removed. Restart Premiere Pro.
echo   Premiere's setting that allows panels from outside Adobe's store is still on, in case other panels need it.
choice /m "  Turn that setting off as well"
if errorlevel 2 goto done
for %%v in ({versions}) do reg delete "HKCU\Software\Adobe\CSXS.%%v" /v PlayerDebugMode /f >nul 2>nul
:done
pause
"""
MAC = """#!/bin/bash
cd "$(dirname "$0")" || exit 1
to="$HOME/Library/Application Support/Adobe/CEP/extensions/{name}"
mkdir -p "$(dirname "$to")" && rm -rf "$to" && cp -R "{name}" "$to" || {{ echo "The panel could not be copied."; exit 1; }}
# Premiere loads panels that did not come from Adobe's store only when this setting is on.
for v in {versions}; do defaults write com.adobe.CSXS.$v PlayerDebugMode 1; done
killall cfprefsd 2>/dev/null
echo "Installed. Restart Premiere Pro, then open Window > Extensions > Kirinuki and press Connect."
"""
MAC_OFF = """#!/bin/bash
rm -rf "$HOME/Library/Application Support/Adobe/CEP/extensions/{name}"
echo "Removed. Restart Premiere Pro."
echo "To also stop Premiere loading other panels from outside Adobe's store, run:"
echo "  for v in {versions}; do defaults delete com.adobe.CSXS.\\$v PlayerDebugMode; done"
"""
README = """Kirinuki for Premiere Pro {version}
Works with Premiere Pro 2018 (12.0) and later.

1. Extract this zip file.
2. Windows: double-click "Install on Windows.cmd". If Windows warns about it, choose More info, then Run anyway.
   Mac: right-click "Install on Mac.command" and choose Open.
3. Restart Premiere Pro and open Window > Extensions > Kirinuki.
4. Press Connect. Your browser opens {url}, where you confirm the code.

The installer copies the panel into your own Adobe folder and turns on the Premiere setting that allows panels which
did not come from Adobe's store. Other such panels can then load too. The uninstaller can turn it off again.
"""


def package(url):
    """A zip file for people who use the app at `url`."""
    fill = dict(name=NAME, versions=" ".join(map(str, VERSIONS)), version=config.VERSION, url=url)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            z.writestr(f"Kirinuki/{NAME}/{f}", (FOLDER / f).read_bytes())
        z.writestr(f"Kirinuki/{NAME}/config.json", json.dumps(dict(url=url, version=config.VERSION)))
        z.writestr("Kirinuki/Read me.txt", README.format(**fill).replace("\n", "\r\n"))
        for name, text in (("Install on Windows.cmd", WINDOWS), ("Uninstall on Windows.cmd", WINDOWS_OFF)):
            z.writestr(f"Kirinuki/{name}", text.format(**fill).replace("\n", "\r\n"))
        for name, text in (("Install on Mac.command", MAC), ("Uninstall on Mac.command", MAC_OFF)):
            i = zipfile.ZipInfo(f"Kirinuki/{name}")
            i.external_attr, i.create_system = 0o755 << 16, 3  # keeps it runnable
            z.writestr(i, text.format(**fill))
    return out.getvalue()


def install(url):
    """The same as the installers above, for Kirinuki running as a program on the computer Premiere is on"""
    base = Path(os.environ["APPDATA"]) if system.WINDOWS else Path.home() / "Library/Application Support"
    to = base / "Adobe/CEP/extensions" / NAME
    new = to.with_name(NAME + ".new")
    shutil.rmtree(new, ignore_errors=True)
    for f in FILES:
        (new / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FOLDER / f, new / f)
    (new / "config.json").write_text(json.dumps(dict(url=url, version=config.VERSION)), "utf-8")
    if to.exists():
        shutil.rmtree(to)
    new.rename(to)
    for v in VERSIONS:
        if system.WINDOWS:
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Adobe\CSXS.{v}") as k:
                winreg.SetValueEx(k, "PlayerDebugMode", 0, winreg.REG_SZ, "1")
        else:
            subprocess.run(["defaults", "write", f"com.adobe.CSXS.{v}", "PlayerDebugMode", "1"], check=True, capture_output=True, timeout=20)
    return to
