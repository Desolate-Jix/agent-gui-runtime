"""Same-origin loopback UI, separate from the browser-denying MCP transport."""
import json
from pathlib import Path
import secrets

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response


_CONTENT_TRANSLATIONS_LIMIT = 1024 * 1024


def _with_content_translations(studio, state):
    """Attach optional local display copy without changing authored state."""
    data_root = getattr(studio, "data_root", None)
    if data_root is None or type(state) is not dict:
        return state
    memory_ids, pending = set(), [state]
    while pending:
        value = pending.pop()
        if type(value) is dict:
            if type(value.get("memory_id")) is str:
                memory_ids.add(value["memory_id"])
            pending.extend(item for item in value.values() if type(item) in (dict, list))
        elif type(value) is list:
            pending.extend(item for item in value if type(item) in (dict, list))
    if not memory_ids:
        return state
    try:
        path = Path(data_root) / "function-studio" / "translations.json"
        with path.open("rb") as source:
            raw = source.read(_CONTENT_TRANSLATIONS_LIMIT + 1)
        if len(raw) > _CONTENT_TRANSLATIONS_LIMIT:
            return state
        translations = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, TypeError, RecursionError):
        return state
    if type(translations) is not dict:
        return state
    relevant = {}
    for memory_id in memory_ids:
        entries = translations.get(memory_id)
        if type(entries) is not dict:
            continue
        clean = {}
        for source_text, languages in entries.items():
            if not source_text or type(languages) is not dict:
                continue
            translated = {language: text for language, text in languages.items()
                          if language in ("en", "zh-CN") and type(text) is str and text}
            if translated:
                clean[source_text] = translated
        if clean:
            relevant[memory_id] = clean
    return {**state, "content_translations": relevant} if relevant else state


def create_studio_app(studio, *, origin, token=None):
    from urllib.parse import urlsplit
    parsed = urlsplit(origin)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port or parsed.path:
        raise ValueError("studio_requires_loopback_origin")
    token = token or secrets.token_urlsafe(32)
    assets = Path(__file__).with_name("web")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def boundary(request, call_next):
        if request.headers.get("host") != parsed.netloc:
            return Response("Host rejected", status_code=403)
        if request.headers.get("origin") not in (None, origin):
            return Response("Origin rejected", status_code=403)
        if request.url.path.startswith("/api/") and not secrets.compare_digest(
                request.headers.get("x-studio-token", ""), token):
            return Response("Session token required", status_code=403)
        response = await call_next(request)
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"})
        return response

    @app.get("/")
    def index():
        return HTMLResponse((assets / "index.html").read_text(encoding="utf-8")
            .replace("__STUDIO_TOKEN__", token).replace("__STUDIO_PREFERENCES__", "recording-display-v1"))

    @app.get("/studio.css")
    def stylesheet():
        return Response((assets / "studio.css").read_bytes(), media_type="text/css")

    @app.get("/studio.js")
    def javascript():
        return Response((assets / "studio.js").read_bytes(), media_type="text/javascript")

    @app.get("/api/state")
    def state():
        return _with_content_translations(studio, studio.state())

    @app.post("/api/preferences")
    async def preferences(request: Request):
        import json
        from starlette.concurrency import run_in_threadpool
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 1024:
                raise HTTPException(status_code=413, detail="展示设置过大。")
        try:
            value = json.loads(body)
            if type(value) is not dict or set(value) - {"ui_language", "recording_id"} or "ui_language" not in value:
                raise ValueError("studio_display_preferences_invalid")
            if value.get("recording_id") is not None and type(value["recording_id"]) is not str:
                raise ValueError("studio_display_preferences_invalid")
            return await run_in_threadpool(studio.set_ui_language, value["ui_language"],
                                          recording_id=value.get("recording_id"))
        except (ValueError, TypeError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/images/{image_id}")
    def image(image_id: str):
        try:
            return Response(studio.image_bytes(image_id), media_type="image/png")
        except (ValueError, OSError, KeyError) as error:
            raise HTTPException(status_code=404, detail="原图不可用或已改变，请保留原记录。") from error

    @app.post("/api/automation-settings")
    async def automation_settings(request: Request):
        from starlette.concurrency import run_in_threadpool
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 1024:
                raise HTTPException(status_code=413, detail="学习设置过大。")
        try:
            value = json.loads(body)
            if (type(value) is dict and set(value) == {"live_assistance_enabled"}
                    and type(value["live_assistance_enabled"]) is bool):
                return await run_in_threadpool(studio.set_live_assistance_enabled, value["live_assistance_enabled"])
            if (type(value) is not dict or set(value) != {"learning_enabled"}
                    or type(value["learning_enabled"]) is not bool):
                raise ValueError("function_memory_learning_enabled_invalid")
            return await run_in_threadpool(studio.set_learning_enabled, value["learning_enabled"])
        except (ValueError, TypeError, OSError) as error:
            raise HTTPException(status_code=409, detail="学习设置未保存，请刷新后重试。") from error

    @app.post("/api/actions")
    async def action(request: Request):
        # Parse a bounded body; no filesystem paths or commands are accepted by
        # the HTTP layer. The controller exposes a closed set of UI actions.
        import json
        from starlette.concurrency import run_in_threadpool
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 1024 * 1024:
                raise HTTPException(status_code=413, detail="编辑内容过大。")
        try:
            value = json.loads(body)
            def act():
                return _with_content_translations(studio, studio.action(value, require_switch_binding=True))
            return await run_in_threadpool(act)
        except (ValueError, PermissionError, KeyError, TypeError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    return app
