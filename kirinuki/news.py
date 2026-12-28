"""Whether there is a newer Kirinuki. It asks GitHub, and only when an admin presses the button or has turned on asking once a day.
The question holds nothing about this copy or its videos."""
import re
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException

from . import auth, config, settings

api = APIRouter(prefix="/api/admin/news")
Admin = Depends(auth.admin)
URL = "https://api.github.com/repos/YABAI-INC/kirinuki/releases?per_page=20"


def _number(v):
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", str(v).strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None  # early versions such as 3.0.0-rc1 are nobody's business


def look():
    r = httpx.get(URL, headers={"accept": "application/vnd.github+json", "user-agent": "kirinuki"}, timeout=15, follow_redirects=True)
    if r.status_code not in (200, 404):
        raise ValueError(f"GitHub answered {r.status_code}")
    here, out = _number(config.VERSION), []
    for x in r.json() if r.status_code == 200 else []:
        n = _number(x.get("tag_name", ""))
        if n and n > here and not x.get("draft") and not x.get("prerelease"):
            out.append((n, dict(version=".".join(map(str, n)), at=str(x.get("published_at") or "")[:10], notes=str(x.get("body") or "")[:20_000])))
    settings.put("news", dict(at=time.time(), newer=[x for _, x in sorted(out, key=lambda x: x[0], reverse=True)]))


def daily():
    if settings.get("updates") and time.time() - settings.get("news").get("at", 0) > 86400:
        look()


@api.get("")
def known(u=Admin):
    """What was found last. Versions installed since then no longer count."""
    n = settings.get("news")
    return dict(n, version=config.VERSION, daily=settings.get("updates"), newer=[x for x in n.get("newer", []) if _number(x["version"]) > _number(config.VERSION)],
                page="https://github.com/YABAI-INC/kirinuki/releases")


@api.post("")
def ask(u=Admin):
    try:
        look()
    except (httpx.HTTPError, ValueError) as e:
        raise HTTPException(502, f"The list of versions could not be read: {e}")
    return known(u)
