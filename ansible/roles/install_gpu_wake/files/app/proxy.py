from __future__ import annotations

import asyncio
import html
import logging
import ssl
from typing import AsyncIterator

import httpx
import websockets
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from app.state import WakeManager

logger = logging.getLogger("gpu_wake.proxy")

HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)


def _strip_port(host: str) -> str:
    return host.split(":", 1)[0].strip().lower()


def _client_ip(request: Request) -> str | None:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else None


def _wants_html(request: Request) -> bool:
    if request.method not in ("GET", "HEAD"):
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


def create_proxy_app(
    manager: WakeManager,
    upstream_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    app = FastAPI(title="GPU Wake Proxy", docs_url=None, redoc_url=None, openapi_url=None)
    client = upstream_client or httpx.AsyncClient(
        verify=False,
        timeout=httpx.Timeout(connect=30.0, read=3600.0, write=3600.0, pool=30.0),
        follow_redirects=False,
    )
    app.state.upstream_client = client

    @app.get("/__gpu_wake/status")
    async def wake_status(request: Request) -> JSONResponse:
        host = _strip_port(request.headers.get("host", ""))
        return JSONResponse(manager.status_snapshot(host=host), headers={"Cache-Control": "no-store"})

    @app.websocket("/{path:path}")
    async def proxy_websocket(websocket: WebSocket, path: str) -> None:
        host = _strip_port(websocket.headers.get("host", ""))
        if host not in manager.settings.trigger_hosts:
            await websocket.close(code=1008)
            return

        xff = websocket.headers.get("x-forwarded-for")
        client_ip = xff.split(",")[0].strip() if xff else (websocket.client.host if websocket.client else None)

        if not manager.is_service_ready(host):
            await manager.trigger_wake(client_ip)
            ready = await manager.wait_until_ready(host)
            if not ready:
                await websocket.close(code=1013)
                return

        await websocket.accept()
        query = websocket.url.query
        target_url = f"wss://{manager.settings.gpu_host}/{path}" + (f"?{query}" if query else "")
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE

        forward_headers = {
            k: v
            for k, v in websocket.headers.items()
            if k.lower() not in HOP_BY_HOP_HEADERS
            and not k.lower().startswith("sec-websocket-")
            and k.lower() != "host"
        }
        forward_headers["Host"] = host

        manager.begin_request(client_ip)
        try:
            async with websockets.connect(
                target_url,
                additional_headers=forward_headers,
                ssl=ssl_ctx,
                max_size=64 * 1024 * 1024,
            ) as upstream_ws:
                async def c2u() -> None:
                    try:
                        while True:
                            msg = await websocket.receive()
                            if msg["type"] == "websocket.disconnect":
                                break
                            manager.touch_activity(client_ip)
                            if msg.get("text") is not None:
                                await upstream_ws.send(msg["text"])
                            elif msg.get("bytes") is not None:
                                await upstream_ws.send(msg["bytes"])
                    except WebSocketDisconnect:
                        pass

                async def u2c() -> None:
                    try:
                        async for data in upstream_ws:
                            manager.touch_activity(client_ip)
                            if isinstance(data, str):
                                await websocket.send_text(data)
                            else:
                                await websocket.send_bytes(data)
                    except websockets.ConnectionClosed:
                        pass

                done, pending = await asyncio.wait(
                    [asyncio.create_task(c2u()), asyncio.create_task(u2c())],
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
        except Exception as exc:
            logger.warning("WebSocket proxy error for %s: %s", host, exc)
            try:
                await websocket.close(code=1011)
            except Exception:
                pass
        finally:
            manager.end_request(client_ip)

    @app.api_route(
        "/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    async def proxy_http(request: Request, path: str) -> Response:
        host = _strip_port(request.headers.get("host", ""))
        if host not in manager.settings.trigger_hosts:
            return Response(content="Unknown host", status_code=404)

        client_ip = _client_ip(request)

        # Fast-path check; if asleep or still waking, wake on demand
        if not manager.is_service_ready(host):
            await manager.trigger_wake(client_ip)
            if _wants_html(request):
                return HTMLResponse(
                    content=_render_loading_page(host),
                    status_code=503,
                    headers={"Cache-Control": "no-store", "Retry-After": "5"},
                )
            ready = await manager.wait_until_ready(
                host,
                is_disconnected=request.is_disconnected,
            )
            if not ready:
                return JSONResponse(
                    {
                        "error": "GPU node did not become ready in time",
                        "status": manager.status_snapshot(host=host),
                    },
                    status_code=503,
                    headers={"Retry-After": "10"},
                )

        # Forward to gpu VM (unbuffered streaming)
        query = request.url.query
        target_url = f"https://{manager.settings.gpu_host}/{path}" + (f"?{query}" if query else "")
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in HOP_BY_HOP_HEADERS and k.lower() != "host"
        }
        headers["Host"] = host

        body = await request.body()
        upstream_req = client.build_request(
            method=request.method,
            url=target_url,
            headers=headers,
            content=body,
        )

        manager.begin_request(client_ip)
        try:
            upstream_resp = await client.send(upstream_req, stream=True)
        except Exception as exc:
            manager.end_request(client_ip)
            # Mark service unready so subsequent requests re-probe/wake cleanly
            manager.services_ready[host] = False
            logger.warning("Upstream request to %s failed: %s", host, exc)
            return JSONResponse(
                {"error": f"Upstream {host} unavailable: {exc}"},
                status_code=502,
            )

        resp_headers = {
            k: v
            for k, v in upstream_resp.headers.items()
            if k.lower() not in HOP_BY_HOP_HEADERS
        }

        async def body_stream() -> AsyncIterator[bytes]:
            try:
                if upstream_resp.is_stream_consumed:
                    if upstream_resp.content:
                        manager.touch_activity(client_ip)
                        yield upstream_resp.content
                else:
                    async for chunk in upstream_resp.aiter_raw():
                        manager.touch_activity(client_ip)
                        yield chunk
            finally:
                await upstream_resp.aclose()
                manager.end_request(client_ip)

        return StreamingResponse(
            body_stream(),
            status_code=upstream_resp.status_code,
            headers=resp_headers,
        )

    return app
