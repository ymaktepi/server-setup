from __future__ import annotations

import html
import logging
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from app.state import WakeManager

logger = logging.getLogger("gpu_wake.auth")

LOADING_HTML = Path(__file__).with_name("loading.html").read_text(encoding="utf-8")


def _strip_port(host: str) -> str:
    return host.split(":", 1)[0].strip().lower()


def _client_ip(request: Request) -> str | None:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else None


def _wants_html(request: Request) -> bool:
    method = request.headers.get("x-forwarded-method", request.method).upper()
    if method not in ("GET", "HEAD"):
        return False
    accept = request.headers.get("accept", "")
    return "text/html" in accept.lower()


def _render_loading_page(host: str) -> str:
    safe_host = html.escape(host)
    service_label = html.escape(host.split(".")[0].capitalize())
    return (
        LOADING_HTML.replace("{{service_label}}", service_label)
        .replace("{{host}}", safe_host)
    )


def create_proxy_app(manager: WakeManager) -> FastAPI:
    """Traefik forwardAuth + loading-page status app (no data-plane proxying)."""
    app = FastAPI(title="GPU Wake Auth", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/__gpu_wake/status")
    async def wake_status(request: Request) -> JSONResponse:
        host = _strip_port(request.headers.get("x-forwarded-host") or request.headers.get("host", ""))
        return JSONResponse(manager.status_snapshot(host=host), headers={"Cache-Control": "no-store"})

    @app.api_route(
        "/__gpu_wake/auth",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    async def forward_auth(request: Request) -> Response:
        host = _strip_port(request.headers.get("x-forwarded-host") or request.headers.get("host", ""))
        if host not in manager.settings.trigger_hosts:
            return Response(status_code=200)

        client_ip = _client_ip(request)
        if manager.is_service_ready(host):
            manager.touch_activity(client_ip)
            return Response(status_code=200)

        await manager.trigger_wake(client_ip)
        if _wants_html(request):
            return HTMLResponse(
                content=_render_loading_page(host),
                status_code=503,
                headers={"Cache-Control": "no-store", "Retry-After": "5"},
            )
        return JSONResponse(
            {
                "detail": "GPU node is waking up; please retry shortly.",
                "status": manager.status_snapshot(host=host),
            },
            status_code=503,
            headers={"Cache-Control": "no-store", "Retry-After": "30"},
        )

    return app
