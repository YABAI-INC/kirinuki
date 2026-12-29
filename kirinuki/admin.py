"""Running the app for other people: accounts, invitations, settings, backups and what has been happening."""
import os
import shutil
import smtplib

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from . import accounts, auth, config, files, hw, jobs, library, local, models, ops, settings
from .db import one, rows, run
from .ops import record

api = APIRouter(prefix="/api")
Admin = Depends(auth.admin)


@api.get("/users")
def users(u=Admin):
    """How much people use, never what they have."""
    found = rows("SELECT id,name,email,email_ok,waiting,admin,active,quota,created,seen,(SELECT count(*) FROM videos WHERE user_id=users.id) videos,"
                "(SELECT coalesce(sum(size),0) FROM videos WHERE user_id=users.id AND folder_id IS NULL) uploaded FROM users ORDER BY name")
    return [dict(r, folder="" if library.in_bucket() else str(library.uploads(r["id"]))) for r in found]


@api.post("/users")
def add_user(request: Request, name: str = Body(), password: str = Body(), admin: bool = Body(False), u=Admin):
    uid = auth.create_user(name, password, admin)
    record(u, "Created a user", name, auth.address(request))
    return dict(id=uid)


def _other(uid, u):
    r = one("SELECT * FROM users WHERE id=?", uid)
    if not r:
        raise HTTPException(404, "Person not found")
    if uid == u["id"]:
        raise HTTPException(400, "Only another administrator can make this change to your account")
    return r


@api.patch("/users/{uid}")
def change_user(uid: int, request: Request, admin: bool | None = Body(None), active: bool | None = Body(None),
                quota: float | None = Body(None), let_in: bool = Body(False), u=Admin):
    """quota is in bytes; below zero goes back to the usual limit. let_in: without a confirmed email."""
    r = _other(uid, u) if admin is not None or active is not None else one("SELECT * FROM users WHERE id=?", uid)
    if not r:
        raise HTTPException(404, "Person not found")
    if admin is not None:
        run("UPDATE users SET admin=? WHERE id=?", int(admin), uid)
        files.settle_rights()
        record(u, "Granted administrator rights" if admin else "Revoked administrator rights", r["name"], auth.address(request))
    if active is not None:
        run("UPDATE users SET active=? WHERE id=?", int(active), uid)
        if not active:
            run("DELETE FROM sessions WHERE user_id=?", uid)
        record(u, "Reactivated a user" if active else "Suspended a user", r["name"], auth.address(request))
    if let_in:
        run("UPDATE users SET waiting=0 WHERE id=?", uid)
        record(u, "Approved without a verified email address", r["name"], auth.address(request))
    if quota is not None:
        run("UPDATE users SET quota=? WHERE id=?", None if quota < 0 else quota, uid)


@api.delete("/users/{uid}")
def del_user(uid: int, request: Request, u=Admin):
    r = _other(uid, u)
    accounts.delete_account(uid)
    record(u, "Deleted a user", r["name"], auth.address(request))


@api.post("/users/{uid}/reset")
def reset_link(uid: int, request: Request, u=Admin):
    r = _other(uid, u)
    record(u, "Created a password reset link", r["name"], auth.address(request))
    return dict(url=f"{auth.base_url(request)}/#/reset/{auth.make_link('reset', 24, uid)}")


@api.post("/invites")
def new_invite(request: Request, admin: bool = Body(False), note: str = Body(""), u=Admin):
    record(u, "Created an invitation", note[:60], auth.address(request))
    return local.code(request, auth.make_link("invite", 7 * 24, token=auth.short(10), admin=admin, note=note.strip()[:60]))


@api.get("/invites")
def invites(u=Admin):
    return rows("SELECT rowid id,json_extract(data,'$.note') note,json_extract(data,'$.admin') admin,created,expires FROM links "
                "WHERE kind='invite' AND expires>unixepoch() ORDER BY created DESC")


@api.delete("/invites/{iid}")
def drop_invite(iid: int, u=Admin):
    run("DELETE FROM links WHERE rowid=? AND kind='invite'", iid)


@api.get("/admin")
def overview(request: Request, u=Admin):
    disk = shutil.disk_usage(config.DATA)
    folder = lambda p: sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0  # noqa: E731
    return dict(version=config.VERSION, settings=settings.everything(), mail=bool(config.SMTP), url=auth.base_url(request),
                secure=auth.base_url(request).startswith("https:"), working=request.app.state.supervisor.busy(),
                queue={r["status"]: r["n"] for r in rows("SELECT status,count(*) n FROM jobs GROUP BY status")},
                disk=dict(free=disk.free, total=disk.total, database=(config.DATA / "kirinuki.db").stat().st_size,
                          uploads=one("SELECT coalesce(sum(size),0) n FROM videos WHERE folder_id IS NULL")["n"], cache=folder(config.DATA / "cache"), backups=folder(config.DATA / "backups")),
                backups=ops.backups(), activity=rows("SELECT at,who,action,detail,ip FROM activity ORDER BY id DESC LIMIT 200"))


@api.post("/admin/settings")
def change_settings(request: Request, values: dict = Body(embed=True), u=Admin):
    for k, v in values.items():
        try:
            settings.put(k, v)
        except (ValueError, TypeError) as e:
            raise HTTPException(400, f"{k}: {e}")
    record(u, "Changed settings", ", ".join(f"{k} {v}" for k, v in values.items()), auth.address(request))
    jobs.wake()
    return settings.everything()


@api.post("/admin/mail")
def test_mail(request: Request, to: str = Body(embed=True), u=Admin):
    """Send one message now and say what the mail server answered."""
    to = auth.clean_email(to)
    if not config.SMTP or not to:
        raise HTTPException(400, "Enter an email address" if config.SMTP else "Email is not configured")
    try:
        ops._send(to, "Kirinuki test email", f"This is a test from {auth.base_url(request)}. Email delivery is configured correctly.\n")
    except (OSError, smtplib.SMTPException) as e:
        raise HTTPException(502, f"The mail server rejected the message: {e}")


@api.post("/admin/backup")
def backup_now(request: Request, u=Admin):
    if shutil.disk_usage(config.DATA).free < 2 * (config.DATA / "kirinuki.db").stat().st_size:
        raise HTTPException(507, "Not enough disk space for a backup")
    f = ops.backup()
    record(u, "Created a backup", f.name, auth.address(request))
    return ops.backups()


@api.get("/admin/backups/{name}")
def get_backup(name: str, request: Request, u=Admin):
    if name not in {b["name"] for b in ops.backups()}:
        raise HTTPException(404, "Backup not found")
    record(u, "Downloaded a backup", name, auth.address(request))
    return FileResponse(config.DATA / "backups" / name, filename=name)


@api.get("/admin/log")
def read_log(which: str = "kirinuki", u=Admin):
    return ops.tail("worker" if which == "worker" else "kirinuki")


@api.post("/hardware")
def set_hardware(prefer: str | None = Body(None), check: bool = Body(False), engine: str | None = Body(None), u=Admin):
    """`engine`: the networks that search. What one has read means nothing to the other, so every video is read again."""
    if engine and engine != models.engine():
        if engine not in models.ENGINES or os.environ.get("KIRINUKI_ENGINE"):
            raise HTTPException(400, "The search model is set by the KIRINUKI_ENGINE environment variable" if engine in models.ENGINES else "Unknown search model")
        settings.put("engine", engine)
        n = library.renew()
        record(u, "Changed the search model", f"{engine}, {n} videos are read again")
        jobs.wake()
    if check:
        hw.state(refresh=True)
    if prefer:
        try:
            hw.prefer(prefer)
        except ValueError as e:
            raise HTTPException(400, str(e))
    return hw.report()
