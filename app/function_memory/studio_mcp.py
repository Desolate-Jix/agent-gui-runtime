"""Serve the learning UI alongside native MCP over one existing session.

The MCP app retains authentication, ownership and service lifecycle. The UI
receives its own same-origin token and never receives the MCP connection token.
"""
from __future__ import annotations

from starlette.types import Receive, Scope, Send

from app.instant_mcp_http import DEFAULT_TOKEN_ENV, create_instant_http_app
from .studio import FunctionStudio
from .studio_http import create_studio_app


class StudioMcpApp:
    def __init__(self, mcp_app, studio, studio_app):
        self.mcp_app, self.studio, self.studio_app = mcp_app, studio, studio_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] == "lifespan":
            try:
                await self.mcp_app(scope, receive, send)
            finally:
                self.studio.close()
        elif path == "/mcp" or path.startswith("/mcp/"):
            await self.mcp_app(scope, receive, send)
        else:
            await self.studio_app(scope, receive, send)

    def close(self) -> None:
        # Native MCP already serializes and deduplicates shutdown. Closing a
        # browser or its UI controller does not close this shared service.
        try:
            self.studio.close()
        finally:
            self.mcp_app.close()


def create_studio_mcp_app(session, *, root, data_root, origin,
                          token_env=DEFAULT_TOKEN_ENV):
    studio = FunctionStudio(root, data_root, shared_session=session)
    mcp_app = create_instant_http_app(session, token_env=token_env, learning_studio=studio)
    studio_app = create_studio_app(studio, origin=origin)
    return StudioMcpApp(mcp_app, studio, studio_app)
