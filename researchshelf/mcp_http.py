"""Agent tools served by ResearchShelf itself: MCP over Streamable HTTP at
``/mcp``.

The tools are the command-line MCP server's (``mcp_server.build_server``),
calling the REST API in process. Each MCP request must carry an API key or
sign-in token as ``Authorization: Bearer …``; it is checked here before the
request reaches MCP, and every tool call is made with that same token, so
an agent can see and do exactly what the key's owner can. Stateless: no
session survives between requests, which suits a server behind a proxy.
"""

import json
from contextlib import asynccontextmanager

import anyio
import httpx

from . import mcp_server, server_settings
from .deps import resolve_token

PATH = "/mcp"


def _bearer(headers) -> str:
    value = headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


async def _reply(send, status: int, message: str, extra: list | None = None) -> None:
    body = json.dumps({"detail": message}).encode()
    await send({
        "type": "http.response.start", "status": status,
        "headers": [(b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()), *(extra or [])],
    })
    await send({"type": "http.response.body", "body": body})


class Endpoint:
    """The ``/mcp`` route: the on/off switch and the token check in front
    of the MCP app."""

    def __init__(self, app, inner):
        self.app = app
        self.inner = inner

    def _user_id(self, token: str) -> int | None:
        with self.app.state.sessionmaker() as db:
            user = resolve_token(db, token, "MCP agent")
            db.commit()
            return user.id if user is not None else None

    async def __call__(self, scope, receive, send):
        if not server_settings.live("mcp_http_enabled"):
            await _reply(send, 404, "Agent tools are turned off on this server")
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        token = _bearer(headers)
        if not token or await anyio.to_thread.run_sync(self._user_id, token) is None:
            await _reply(send, 401, "Send an API key as 'Authorization: Bearer <key>'",
                         [(b"www-authenticate", b'Bearer realm="researchshelf"')])
            return
        await self.inner(scope, receive, send)


def build(app):
    """The MCP server for ``app`` and its route, or (None, None) without
    the mcp package."""
    if mcp_server.FastMCP is None:
        return None, None
    from mcp.server.transport_security import TransportSecuritySettings

    holder: dict = {}

    def request():
        return holder["mcp"].get_context().request_context.request

    def token() -> str:
        return _bearer(request().headers)

    def public_url() -> str:
        configured = server_settings.live("public_url")
        if configured:
            return configured
        url = request().base_url
        return f"{url.scheme}://{url.netloc}"

    mcp = mcp_server.build_server(
        "http://researchshelf.internal",
        transport=httpx.ASGITransport(app=app),
        token_getter=token,
        public_url=public_url,
        stateless_http=True,
        json_response=True,
        # FastMCP configures root logging at this level; INFO would log
        # every HTTP call the server makes.
        log_level="WARNING",
        streamable_http_path=PATH,
        # Requests are authenticated by bearer token, which a page that
        # rebinds DNS can't supply, so any Host the server is reached by works.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    holder["mcp"] = mcp
    return mcp, Endpoint(app, mcp.streamable_http_app())


@asynccontextmanager
async def lifespan(app):
    mcp = getattr(app.state, "mcp", None)
    if mcp is None:
        yield
        return
    async with mcp.session_manager.run():
        yield
