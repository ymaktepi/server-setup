from __future__ import annotations

import html
import logging

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from app.state import WakeManager

logger = logging.getLogger("gpu_wake.auth")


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
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Waking {service_label}…</title>
  <style>
    :root {{ color-scheme: dark; }}
    body {{
      margin: 0; min-height: 100vh; display: grid; place-items: center;
      background: #0f172a; color: #e2e8f0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    .card {{
      width: min(460px, 92vw); background: #1e293b; border: 1px solid #334155;
      border-radius: 14px; padding: 28px; box-shadow: 0 20px 50px rgba(0,0,0,.45);
    }}
    h1 {{ margin: 0 0 6px; font-size: 1.25rem; }}
    .sub {{ margin: 0 0 22px; color: #94a3b8; font-size: 0.9rem; }}
    .steps {{ list-style: none; padding: 0; margin: 0 0 20px; display: grid; gap: 10px; }}
    .step {{
      display: flex; align-items: center; gap: 12px; padding: 10px 12px;
      border-radius: 8px; background: #0f172a; border: 1px solid #1e293b;
      font-size: 0.92rem;
    }}
    .dot {{
      width: 10px; height: 10px; border-radius: 999px; background: #475569; flex-shrink: 0;
    }}
    .step.done .dot {{ background: #22c55e; }}
    .step.active {{ border-color: #38bdf8; }}
    .step.active .dot {{ background: #38bdf8; animation: pulse 1.2s infinite; }}
    @keyframes pulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: 0.3; }} }}
    .meta {{ display: flex; justify-content: space-between; color: #94a3b8; font-size: 0.85rem; }}
    .err {{ margin-top: 14px; color: #f87171; font-size: 0.88rem; display: none; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Waking up GPU node for {service_label}</h1>
    <p class="sub">{safe_host} &mdash; usually takes ~3–4 minutes from cold power-off.</p>
    <ul class="steps">
      <li class="step active" id="s-host"><span class="dot"></span><span>Booting Proxmox GPU host (Wake-on-LAN)</span></li>
      <li class="step" id="s-vm"><span class="dot"></span><span>Starting GPU virtual machine</span></li>
      <li class="step" id="s-svc"><span class="dot"></span><span>Loading {service_label} model into RAM / VRAM</span></li>
    </ul>
    <div class="meta">
      <span id="detail">Sending Wake-on-LAN…</span>
      <span id="elapsed">0s</span>
    </div>
    <div class="err" id="err"></div>
  </div>
  <script>
    const start = Date.now();
    function setStep(id, cls) {{
      document.getElementById(id).className = "step " + cls;
    }}
    async function poll() {{
      try {{
        const r = await fetch("/__gpu_wake/status", {{ cache: "no-store" }});
        const d = await r.json();
        document.getElementById("detail").textContent = d.detail || d.state;
        const sec = d.elapsed_seconds != null ? Math.round(d.elapsed_seconds) : Math.round((Date.now() - start) / 1000);
        document.getElementById("elapsed").textContent = sec + "s";

        setStep("s-host", d.node_online ? "done" : "active");
        setStep("s-vm", d.vm_running ? "done" : (d.node_online ? "active" : ""));
        setStep("s-svc", d.service_ready ? "done" : (d.vm_running ? "active" : ""));

        const errEl = document.getElementById("err");
        if (d.error) {{
          errEl.textContent = d.error;
          errEl.style.display = "block";
        }} else {{
          errEl.style.display = "none";
        }}

        if (d.service_ready) {{
          window.location.reload();
          return;
        }}
      }} catch (e) {{
        document.getElementById("detail").textContent = "Reconnecting…";
      }}
      setTimeout(poll, 2000);
    }}
    poll();
  </script>
</body>
</html>"""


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
