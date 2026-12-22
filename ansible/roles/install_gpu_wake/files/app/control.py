from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.state import WakeManager

templates = Jinja2Templates(directory=str(Path(__file__).parent))


class InhibitRequest(BaseModel):
    minutes: Optional[int] = None
    indefinite: bool = False
    clear: bool = False


def create_control_app(manager: WakeManager) -> FastAPI:
    app = FastAPI(title="GPU Wake Control", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="control.html",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/status")
    async def api_status() -> JSONResponse:
        return JSONResponse(manager.status_snapshot(), headers={"Cache-Control": "no-store"})

    @app.post("/api/wake")
    async def api_wake() -> JSONResponse:
        await manager.trigger_wake()
        return JSONResponse(manager.status_snapshot())

    @app.post("/api/sleep")
    async def api_sleep() -> JSONResponse:
        started = await manager.trigger_sleep(force=True)
        return JSONResponse({"started": started, "status": manager.status_snapshot()})

    @app.post("/api/inhibit")
    async def api_inhibit(body: InhibitRequest) -> JSONResponse:
        manager.set_inhibit(
            minutes=body.minutes,
            indefinite=body.indefinite,
            clear=body.clear,
        )
        return JSONResponse(manager.status_snapshot())

    return app
