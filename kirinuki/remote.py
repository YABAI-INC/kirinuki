"""The assistant's tools over HTTP at /mcp, so an AI assistant needs only an address and a key and not a copy of this program."""
import logging
from contextlib import asynccontextmanager

from mcp.server.transport_security import TransportSecuritySettings
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from . import auth, tools

logging.getLogger("mcp").setLevel(logging.WARNING)
_inner = None


@asynccontextmanager
async def running():
    """Has to be entered while the app runs. Each request stands alone and carries its own key."""
    global _inner
    _inner = tools.app.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True,
                                           transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    async with tools.app.session_manager.run():  # host names are already checked by the app in front
        yield


class Door:
    """An ASGI app: checks the key, then hands over."""

    async def __call__(self, scope, receive, send):
        head = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
        key = head[7:] if head.startswith("Bearer ") else ""
        try:
            known = key and await run_in_threadpool(auth.by_key, key)
        except auth.HTTPException:
            known = None
        if not known:
            return await JSONResponse({"detail": "A valid key is needed. Make one in Kirinuki under Settings, Apps."}, 401)(scope, receive, send)
        mark = tools.caller.set(key)
        try:
            await _inner(dict(scope, path="/mcp", raw_path=b"/mcp", root_path=""), receive, send)
        finally:
            tools.caller.reset(mark)
