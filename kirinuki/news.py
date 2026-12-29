"""Whether there is a newer Kirinuki, and installing it (update.py). It asks GitHub, and only when an admin presses the button or has turned on asking once a day.
The question holds nothing about this copy or its videos."""
import re
import time

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException

from . import auth, config, settings, update

api = APIRouter(prefix="/api/admin/news")
Admin = Depends(auth.admin)
URL = f"{update.SOURCE}/releases.json" if update.SOURCE else "https://api.github.com/repos/YABAI-INC/kirinuki/releases?per_page=20"


def _number(v):
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", str(v).strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None  # early versions such as 3.0.0-rc1 are nobody's business


def look():
    r = httpx.get(URL, headers={"accept": "application/vnd.github+json", "user-agent": "kirinuki"}, timeout=15, follow_redirects=True)
    if r.status_code not in (200, 404):
        raise ValueError(f"GitHub returned status {r.status_code}")
    here, out = _number(config.VERSION), []
    for x in r.json() if r.status_code == 200 else []:
        n = _number(x.get("tag_name", ""))
        if n and n > here and not x.get("draft") and not x.get("prerelease"):
            out.append((n, dict(version=".".join(map(str, n)), at=str(x.get("published_at") or "")[:10], notes=str(x.get("body") or "")[:20_000],
                                files={str(f.get("name")): str(f.get("browser_download_url")) for f in x.get("assets") or []})))
    settings.put("news", dict(at=time.time(), newer=[x for _, x in sorted(out, key=lambda x: x[0], reverse=True)]))


def daily():
    if settings.get("updates") and time.time() - settings.get("news").get("at", 0) > 86400:
        look()


@api.get("")
def known(u=Admin):
    """What was found last. Versions installed since then no longer count."""
    n = settings.get("news")
    newer = [{k: v for k, v in x.items() if k != "files"} for x in n.get("newer", []) if _number(x["version"]) > _number(config.VERSION)]
    return dict(n, version=config.VERSION, daily=settings.get("updates"), newer=newer, page=f"{update.REPO}/releases", why_not=_why_not() if newer else "", now=update.now)


def _why_not():
    return "" if update.now["step"] else update.why_not() or ("" if update.server else "This installation was started in a way that does not support automatic restart.")


@api.post("")
def ask(u=Admin):
    try:
        look()
    except (httpx.HTTPError, ValueError) as e:
        raise HTTPException(502, f"The release list could not be retrieved: {e}")
    return known(u)


@api.get("/install")
def progress(u=Admin):
    return update.now


@api.post("/install")
def install(version: str = Body(embed=True), u=Admin):
    """Only a version that the list named, so nobody can point this at another file."""
    x = next((x for x in settings.get("news").get("newer", []) if x["version"] == version and _number(version) > _number(config.VERSION)), None)
    if not x:
        raise HTTPException(404, "Version not found")
    if why := _why_not():
        raise HTTPException(409, why)
    try:
        update.begin(version, x.get("files") or {})
    except ValueError as e:
        raise HTTPException(409, str(e))
    return update.now


@api.delete("/install")
def call_off(u=Admin):
    update.stop()
