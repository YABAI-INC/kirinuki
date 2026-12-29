"""python -m kirinuki COMMAND. Running the app: open, serve, worker, hardware, tools, connect, adduser, passwd, backup, restore. Using it: see cli.py"""
import argparse
import getpass
import os
import sys

from . import cli

if sys.argv[1:2] and sys.argv[1] in cli.COMMANDS:
    sys.exit(cli.main(sys.argv[1:]))

p = argparse.ArgumentParser(prog="kirinuki", epilog=f"Using it from the command line: {', '.join(cli.COMMANDS)}. For example: kirinuki search \"a red car at night\". Add --help to any of them.")
s = p.add_subparsers(dest="cmd")
r = s.add_parser("serve")
r.add_argument("--port", type=int, default=int(os.environ.get("KIRINUKI_PORT", "8765")))
r.add_argument("--host", default=os.environ.get("KIRINUKI_HOST", "127.0.0.1"), help="address to listen on; see docs/HOSTING.md before changing it")
o = s.add_parser("open", help="run as a program of your own: in a window, without signing in")
o.add_argument("--port", type=int)
o.add_argument("--background", action="store_true", help="without a window")
o.add_argument("--browser", action="store_true", help="in the usual browser, not in a window of its own")
w = s.add_parser("worker", help="do queued work; the app starts this by itself. With --server, work for an app on another machine")
w.add_argument("--server", default="", help="its address, such as https://clips.example.com; or set KIRINUKI_SERVER")
w.add_argument("--key", default="", help="made under Admin, Hardware; or set KIRINUKI_KEY, which other people on this machine cannot see")
w.add_argument("--plain", action="store_true", help="allow an address without encryption, on a network you trust")
w.add_argument("--here", action="store_true", help=argparse.SUPPRESS)
w.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
s.add_parser("backup", help="copy the database to data/backups")
b = s.add_parser("restore", help="go back to a backup; stop the app first")
b.add_argument("file")
for c in ("adduser", "passwd"):
    a = s.add_parser(c)
    a.add_argument("name")
    a.add_argument("--admin", action="store_true")
s.add_parser("hardware", help="check which graphics hardware paths work")
s.add_parser("tools", help="serve tools to an assistant over stdio")
n = s.add_parser("update", help="install the newest version while the app is closed, for example on a machine that only works for a server")
n.add_argument("--check", action="store_true", help="only say whether there is one")
c = s.add_parser("connect", help="make the keys that let an assistant and the Premiere panel act for a user")
c.add_argument("name")
c.add_argument("--panel", help="folder of the installed Premiere panel")
c.add_argument("--url", default=os.environ.get("KIRINUKI_URL") or "http://localhost:8765")
a = p.parse_args()

if a.cmd in ("adduser", "passwd"):
    from . import auth
    from .db import one
    pw = os.environ.get("KIRINUKI_PASSWORD") or getpass.getpass("Password (8+ characters): ")
    if a.cmd == "adduser":
        auth.create_user(a.name, pw, a.admin)
    else:
        auth.set_password(one("SELECT id FROM users WHERE name=?", a.name)["id"], pw)
    print("Saved.")
elif a.cmd == "open":
    os.environ["KIRINUKI_LOCAL"] = "1"
    from . import local
    local.main(a.port, a.background, not a.browser)
elif a.cmd == "tools":
    from . import tools
    tools.main()
elif a.cmd == "connect":
    import json
    from pathlib import Path
    from . import auth, config
    from .db import one
    u = one("SELECT id FROM users WHERE name=?", a.name)
    if not u:
        raise SystemExit(f"There is no user called {a.name}")
    f, text = config.DATA / "assistant-key", None
    if a.panel:
        f = Path(a.panel) / "config.json"
        text = json.dumps(dict(url=a.url, version=config.VERSION, key=auth.new_token(u["id"], "premiere", "This computer")))
    f.touch(0o600)
    f.write_text(text or auth.new_token(u["id"], "assistant", "AI assistant on this computer"))
    print(f"Connected as {a.name}.")
elif a.cmd == "hardware":
    from . import hw
    print("Checking each path against a processor-made reference; this takes up to a minute.")
    hw.state(refresh=True)
    r = hw.report()
    print(f"\nGraphics: {'; '.join(r['gpus']) or 'none found'}\nSearch, indexing and speech run on: {r['ai']} ({r['ai_kind']})\n")
    for what in ("decode", "encode"):
        for k, names in r[what].items():
            print(f"{what} {k + '-bit':12} {' > '.join(hw.LABELS[n] for n in names)}")
    print("\nNot usable here:")
    for k, why in r["errors"].items():
        print(f"  {k}: {why}")
elif a.cmd == "worker":
    from . import worker
    server, key = a.server or os.environ.get("KIRINUKI_SERVER", ""), a.key or os.environ.get("KIRINUKI_KEY", "")
    if a.here or not server:
        worker.main(attached=a.here)
    elif not key:
        raise SystemExit("An access key is required. An administrator of the server can create one under Admin, Hardware.")
    elif a.child:
        worker.main(server, key)
    else:
        worker.serve(server, key, a.plain)
elif a.cmd == "backup":
    from . import ops
    print(f"Saved {ops.backup()}")
elif a.cmd == "update":
    import httpx
    from . import config, news, settings, update
    try:
        news.look()
    except (httpx.HTTPError, ValueError) as e:
        raise SystemExit(f"The release list could not be retrieved: {e}")
    new = next(iter(settings.get("news")["newer"]), None)
    if not new or a.check:
        raise SystemExit(print(f"Version {new['version']} is out. This is {config.VERSION}." if new else f"This is version {config.VERSION}, the newest one."))
    if (config.DATA / "running.json").exists():
        raise SystemExit("Kirinuki is running. Update it under Admin, or stop it first: kirinuki quit")
    print(f"Installing version {new['version']}")
    try:
        update._then = update.prepare(new["version"], new["files"])
    except (ValueError, OSError, httpx.HTTPError) as e:
        raise SystemExit(str(e))
    update.finish()
    print("Installed." if not update.system.WINDOWS else "It is put in place as soon as this has closed.")
elif a.cmd == "restore":
    import shutil
    import socket
    from . import config, ops
    with socket.socket() as x:
        if x.connect_ex(("127.0.0.1", config.PORT)) == 0:
            raise SystemExit("Stop the app first.")
    try:
        ops.check(a.file)
    except ValueError as e:
        raise SystemExit(str(e))
    config.DATA.mkdir(parents=True, exist_ok=True)
    live = config.DATA / "kirinuki.db"
    new = live.with_suffix(".restoring")
    shutil.copyfile(a.file, new)
    if live.exists():
        print(f"The database so far is kept as {ops.backup()}")
    for x in ("-wal", "-shm"):
        live.with_name(live.name + x).unlink(missing_ok=True)
    new.replace(live)
    print("Restored. Start the app again.")
else:
    import uvicorn
    port, host = getattr(a, "port", 8765), getattr(a, "host", "127.0.0.1")
    os.environ["KIRINUKI_PORT"] = str(port)
    if host not in ("127.0.0.1", "localhost", "::1") and not os.environ.get("KIRINUKI_URL", "").startswith("https:"):
        print("Warning: other computers can reach this app without encryption, so passwords can be read on the way. See docs/HOSTING.md.")
    from . import update
    update.server = uvicorn.Server(uvicorn.Config("kirinuki.main:app", host=host, port=port, log_level="warning", timeout_graceful_shutdown=10))
    update.again = update.command("serve", *sys.argv[2:])
    try:
        update.server.run()
    except KeyboardInterrupt:
        pass
    if not update.server.started:
        sys.exit(3)
    update.finish()
