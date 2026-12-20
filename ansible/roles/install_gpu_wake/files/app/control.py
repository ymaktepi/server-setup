from __future__ import annotations

from typing import Optional

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from app.state import WakeManager

CONTROL_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>GPU Node Control</title>
  <style>
    :root { color-scheme: dark; }
    body {
      margin: 0; min-height: 100vh; display: grid; place-items: center;
      background: #0f172a; color: #e2e8f0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }
    .card {
      width: min(560px, 94vw); background: #1e293b; border: 1px solid #334155;
      border-radius: 14px; padding: 26px; box-shadow: 0 20px 50px rgba(0,0,0,.45);
    }
    .head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
    h1 { margin: 0; font-size: 1.3rem; }
    .badge {
      padding: 4px 10px; border-radius: 999px; font-size: 0.8rem; font-weight: 600;
      text-transform: uppercase; background: #334155; color: #e2e8f0;
    }
    .badge.ready { background: #14532d; color: #86efac; }
    .badge.off { background: #1e293b; border: 1px solid #475569; color: #94a3b8; }
    .badge.busy { background: #0c4a6e; color: #7dd3fc; }
    .badge.down { background: #7c2d12; color: #fdba74; }
    .grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; margin-bottom: 18px; }
    .box {
      background: #0f172a; border: 1px solid #1e293b; border-radius: 10px; padding: 12px;
    }
    .label { color: #94a3b8; font-size: 0.78rem; margin-bottom: 4px; }
    .val { font-size: 0.98rem; font-weight: 600; }
    .ok { color: #4ade80; }
    .no { color: #94a3b8; }
    .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
    button {
      border: 1px solid #334155; background: #0f172a; color: #e2e8f0;
      padding: 9px 14px; border-radius: 8px; cursor: pointer; font-size: 0.88rem;
    }
    button:hover { border-color: #64748b; background: #1e293b; }
    button.primary { background: #0284c7; border-color: #0284c7; color: #fff; }
    button.primary:hover { background: #0369a1; }
    button.danger { border-color: #991b1b; color: #fca5a5; }
    button.danger:hover { background: #450a0a; }
    .links { margin-top: 18px; padding-top: 14px; border-top: 1px solid #334155; display: flex; gap: 16px; font-size: 0.88rem; }
    a { color: #38bdf8; text-decoration: none; }
    a:hover { text-decoration: underline; }
    .detail { color: #94a3b8; font-size: 0.88rem; margin-bottom: 14px; }
    .err { color: #f87171; font-size: 0.85rem; margin-top: 10px; display: none; }
  </style>
</head>
<body>
  <div class="card">
    <div class="head">
      <h1>GPU Node (proxmox)</h1>
      <span class="badge" id="state-badge">loading</span>
    </div>
    <div class="detail" id="detail">Checking status…</div>
    <div class="grid">
      <div class="box"><div class="label">Proxmox Host / GPU VM</div><div class="val" id="host-vm">-</div></div>
      <div class="box"><div class="label">Services</div><div class="val" id="services">-</div></div>
      <div class="box"><div class="label">Idle Auto-Shutdown</div><div class="val" id="idle">-</div></div>
      <div class="box"><div class="label">In-Flight / Keep Awake</div><div class="val" id="inhibit">-</div></div>
    </div>
    <div class="actions">
      <button class="primary" onclick="post('/api/wake')">Wake Now</button>
      <button class="danger" onclick="post('/api/sleep')">Sleep Now</button>
      <button onclick="post('/api/inhibit', {minutes: 60})">Keep Awake 1h</button>
      <button onclick="post('/api/inhibit', {minutes: 240})">Keep Awake 4h</button>
      <button onclick="post('/api/inhibit', {indefinite: true})">Keep Awake Always</button>
      <button onclick="post('/api/inhibit', {clear: true})">Clear Keep Awake</button>
    </div>
    <div class="err" id="err"></div>
    <div class="links">
      <a href="https://strata.local-dmz.courgettes.club" target="_blank">Open Strata</a>
      <a href="https://ollama.local-dmz.courgettes.club/api/tags" target="_blank">Ollama API</a>
      <a href="https://proxmox.local.courgettes.club" target="_blank">Proxmox Node UI</a>
    </div>
  </div>
  <script>
    function fmtTime(sec) {
      if (sec == null) return "-";
      const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
      return m > 0 ? `${m}m ${s}s` : `${s}s`;
    }
    async function post(url, body) {
      await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : "{}"
      });
      await refresh();
    }
    async function refresh() {
      try {
        const r = await fetch("/api/status", { cache: "no-store" });
        const d = await r.json();
        const badge = document.getElementById("state-badge");
        badge.textContent = d.state.replace(/_/g, " ");
        badge.className = "badge " + (
          d.state === "ready" ? "ready" :
          d.state === "off" ? "off" :
          (d.state === "shutting_down" || d.state === "cooldown") ? "down" : "busy"
        );
        document.getElementById("detail").textContent = d.detail || "";
        document.getElementById("host-vm").innerHTML =
          `<span class="${d.node_online ? 'ok' : 'no'}">Host ${d.node_online ? 'ON' : 'OFF'}</span> / ` +
          `<span class="${d.vm_running ? 'ok' : 'no'}">VM ${d.vm_running ? 'ON' : 'OFF'}</span>`;
        const svcs = Object.entries(d.services || {}).map(
          ([h, ok]) => `<span class="${ok ? 'ok' : 'no'}">${h.split('.')[0]}: ${ok ? 'OK' : 'OFF'}</span>`
        ).join(" · ");
        document.getElementById("services").innerHTML = svcs || "-";
        document.getElementById("idle").textContent =
          d.state !== "ready" ? "Sleeping / transitioning" :
          d.inhibited ? "Paused (Keep Awake)" :
          d.in_flight > 0 ? "Paused (active request)" :
          `In ${fmtTime(d.idle_remaining)}`;
        const inh = d.inhibit_indefinite ? "Always" : (d.inhibited ? fmtTime(d.inhibit_remaining) : "Off");
        document.getElementById("inhibit").textContent = `${d.in_flight} active · ${inh}`;
        const errEl = document.getElementById("err");
        if (d.error) { errEl.textContent = d.error; errEl.style.display = "block"; }
        else { errEl.style.display = "none"; }
      } catch (e) {
        document.getElementById("detail").textContent = "Failed to fetch status";
      }
    }
    refresh();
    setInterval(refresh, 3000);
  </script>
</body>
</html>"""


class InhibitRequest(BaseModel):
    minutes: Optional[int] = None
    indefinite: bool = False
    clear: bool = False


def create_control_app(manager: WakeManager) -> FastAPI:
    app = FastAPI(title="GPU Wake Control", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard() -> HTMLResponse:
        return HTMLResponse(CONTROL_HTML, headers={"Cache-Control": "no-store"})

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
