from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.control import create_control_app
from app.proxmox import ProxmoxClient
from app.proxy import create_proxy_app
from app.state import PowerState, WakeManager


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeCluster:
    """In-memory mock of Proxmox API + GPU VM services + nvidia_gpu_exporter."""

    def __init__(self) -> None:
        self.node_online = False
        self.vm_status = "stopped"
        self.ollama_ready = False
        self.strata_ready = False
        self.gpu_util_ratio = 0.0
        self.ollama_loaded_models: list[dict[str, Any]] = []
        self.events: list[str] = []
        self.wol_count = 0
        self.auto_boot_on_wol = True
        self.auto_stop_on_shutdown = True
        self.fail_first_endpoint = False

    def pve_handler(self, request: httpx.Request) -> httpx.Response:
        if self.fail_first_endpoint and request.url.host == "10.10.0.101":
            return httpx.Response(502, text="bad gateway")

        path = request.url.path
        if request.method == "GET" and path == "/api2/json/nodes":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "node": "proxmox",
                            "status": "online" if self.node_online else "offline",
                        },
                        {"node": "proxmox2", "status": "online"},
                    ]
                },
            )
        if request.method == "POST" and path == "/api2/json/nodes/proxmox/wakeonlan":
            self.wol_count += 1
            self.events.append("wol")
            if self.auto_boot_on_wol:
                self.node_online = True
                self.vm_status = "running"
                self.ollama_ready = True
                self.strata_ready = True
            return httpx.Response(200, json={"data": "74:56:3c:e6:6c:bd"})
        if request.method == "GET" and path == "/api2/json/nodes/proxmox/qemu/302/status/current":
            if not self.node_online:
                return httpx.Response(595, text="node offline")
            return httpx.Response(200, json={"data": {"status": self.vm_status}})
        if request.method == "POST" and path == "/api2/json/nodes/proxmox/qemu/302/status/start":
            self.events.append("vm_start")
            self.vm_status = "running"
            return httpx.Response(200, json={"data": "UPID:start"})
        if request.method == "POST" and path == "/api2/json/nodes/proxmox/qemu/302/status/shutdown":
            self.events.append("vm_shutdown")
            if self.auto_stop_on_shutdown:
                self.vm_status = "stopped"
                self.ollama_ready = False
                self.strata_ready = False
            return httpx.Response(200, json={"data": "UPID:shutdown"})
        if request.method == "POST" and path == "/api2/json/nodes/proxmox/status":
            self.events.append("node_shutdown")
            if self.auto_stop_on_shutdown:
                self.node_online = False
            return httpx.Response(200, json={"data": None})
        return httpx.Response(404, text=f"unhandled {request.method} {path}")

    def gpu_handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.port == 9835 and request.url.path == "/metrics":
            if self.vm_status != "running":
                raise httpx.ConnectError("vm off")
            return httpx.Response(
                200,
                text=(
                    "# HELP nvidia_smi_utilization_gpu_ratio GPU util\n"
                    f'nvidia_smi_utilization_gpu_ratio{{uuid="GPU-1"}} {self.gpu_util_ratio}\n'
                ),
            )
        host = request.headers.get("host", "")
        if host == "ollama.local-dmz.courgettes.club":
            if not self.ollama_ready:
                return httpx.Response(502, text="bad gateway")
            if request.url.path == "/api/ps":
                return httpx.Response(200, json={"models": self.ollama_loaded_models})
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "llama3.1:8b"}]})
        if host == "strata.local-dmz.courgettes.club":
            if not self.strata_ready:
                return httpx.Response(502, text="bad gateway")
            return httpx.Response(200, text="<html>Strata OK</html>")
        return httpx.Response(404, text="unknown")


def make_env(cluster: FakeCluster, clock: FakeClock):
    settings = Settings(
        pve_endpoints=["https://10.10.0.101:8006", "https://10.10.0.103:8006"],
        pve_token_id="gpu-wake@pam!wake-token",
        pve_token_secret="secret",
        idle_timeout=60.0,
        wake_timeout=5.0,
        shutdown_vm_timeout=5.0,
        cooldown_after_off=0.05,
        wake_poll_interval=0.02,
        poll_interval=0.1,
    )
    pve_http = httpx.AsyncClient(transport=httpx.MockTransport(cluster.pve_handler))
    gpu_http = httpx.AsyncClient(transport=httpx.MockTransport(cluster.gpu_handler))
    proxmox = ProxmoxClient(
        endpoints=settings.pve_endpoints,
        token_id=settings.pve_token_id,
        token_secret=settings.pve_token_secret,
        client=pve_http,
    )
    manager = WakeManager(
        settings=settings,
        proxmox=proxmox,
        probe_client=gpu_http,
        clock=clock,
        wall_clock=clock,
    )
    proxy_app = create_proxy_app(manager)
    control_app = create_control_app(manager)
    return settings, manager, proxy_app, control_app


@pytest.mark.asyncio
async def test_browser_forward_auth_returns_loading_page_and_deduplicates_wol():
    cluster = FakeCluster()
    cluster.auto_boot_on_wol = False
    clock = FakeClock()
    _, manager, proxy_app, _ = make_env(cluster, clock)

    transport = httpx.ASGITransport(app=proxy_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r1, r2 = await asyncio.gather(
            client.get(
                "/__gpu_wake/auth",
                headers={
                    "Host": "10.10.0.242",
                    "X-Forwarded-Host": "strata.local-dmz.courgettes.club",
                    "X-Forwarded-Method": "GET",
                    "Accept": "text/html",
                },
            ),
            client.get(
                "/__gpu_wake/auth",
                headers={
                    "Host": "10.10.0.242",
                    "X-Forwarded-Host": "strata.local-dmz.courgettes.club",
                    "X-Forwarded-Method": "GET",
                    "Accept": "text/html",
                },
            ),
        )
        assert r1.status_code == 503
        assert "Waking up GPU node for Strata" in r1.text
        assert r2.status_code == 503

        await asyncio.sleep(0.05)
        assert cluster.wol_count == 1

        # Simulate node + VM + Strata finishing boot
        cluster.node_online = True
        cluster.vm_status = "running"
        cluster.ollama_ready = True
        cluster.strata_ready = True
        await asyncio.sleep(0.1)

        st = await client.get(
            "/__gpu_wake/status",
            headers={"Host": "strata.local-dmz.courgettes.club"},
        )
        assert st.json()["service_ready"] is True

        # Now forwardAuth returns 200 so Traefik proxies directly to gpu VM
        r3 = await client.get(
            "/__gpu_wake/auth",
            headers={
                "Host": "10.10.0.242",
                "X-Forwarded-Host": "strata.local-dmz.courgettes.club",
                "X-Forwarded-Method": "GET",
                "Accept": "text/html",
            },
        )
        assert r3.status_code == 200

    await manager.aclose()


@pytest.mark.asyncio
async def test_api_forward_auth_wakes_with_503_retry_after_then_allows_when_ready():
    cluster = FakeCluster()
    cluster.fail_first_endpoint = True  # also exercises Proxmox failover
    clock = FakeClock()
    _, manager, proxy_app, _ = make_env(cluster, clock)

    transport = httpx.ASGITransport(app=proxy_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/__gpu_wake/auth",
            headers={
                "Host": "10.10.0.242",
                "X-Forwarded-Host": "ollama.local-dmz.courgettes.club",
                "X-Forwarded-Method": "POST",
                "Accept": "application/json",
            },
        )
        assert resp.status_code == 503
        assert resp.headers["retry-after"] == "30"
        assert "waking" in resp.json()["detail"].lower()

        await asyncio.sleep(0.1)
        assert cluster.wol_count == 1

        resp2 = await client.get(
            "/__gpu_wake/auth",
            headers={
                "Host": "10.10.0.242",
                "X-Forwarded-Host": "ollama.local-dmz.courgettes.club",
                "X-Forwarded-Method": "POST",
                "Accept": "application/json",
            },
        )
        assert resp2.status_code == 200

    await manager.aclose()


@pytest.mark.asyncio
async def test_self_ip_does_not_reset_idle_timer():
    cluster = FakeCluster()
    cluster.node_online = True
    cluster.vm_status = "running"
    cluster.ollama_ready = True
    cluster.strata_ready = True
    clock = FakeClock(1000.0)
    _, manager, proxy_app, _ = make_env(cluster, clock)
    await manager.refresh_status()

    clock.advance(40.0)
    transport = httpx.ASGITransport(app=proxy_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/__gpu_wake/auth",
            headers={
                "X-Forwarded-Host": "ollama.local-dmz.courgettes.club",
                "X-Forwarded-For": "10.10.5.102",
            },
        )
        assert resp.status_code == 200
        assert manager.last_activity == 1000.0

        resp2 = await client.get(
            "/__gpu_wake/auth",
            headers={
                "X-Forwarded-Host": "ollama.local-dmz.courgettes.club",
                "X-Forwarded-For": "10.10.0.20",
            },
        )
        assert resp2.status_code == 200
        assert manager.last_activity == 1040.0

    await manager.aclose()


@pytest.mark.asyncio
async def test_idle_shutdown_guards_and_vm_before_host_order():
    cluster = FakeCluster()
    cluster.node_online = True
    cluster.vm_status = "running"
    cluster.ollama_ready = True
    cluster.strata_ready = True
    clock = FakeClock(1000.0)
    _, manager, _, control_app = make_env(cluster, clock)
    await manager.refresh_status()

    control_transport = httpx.ASGITransport(app=control_app)
    async with httpx.AsyncClient(transport=control_transport, base_url="http://ctrl") as ctrl:
        # Inhibited -> must NOT shut down
        await ctrl.post("/api/inhibit", json={"minutes": 60})
        clock.advance(70.0)
        await manager.check_idle_once()
        assert manager.state == PowerState.READY
        assert cluster.events == []

        # Clear inhibit, GPU busy -> must postpone and reset activity
        await ctrl.post("/api/inhibit", json={"clear": True})
        cluster.gpu_util_ratio = 0.55
        await manager.check_idle_once()
        assert manager.state == PowerState.READY
        assert cluster.events == []

        # GPU idle, Ollama has loaded model -> must postpone
        cluster.gpu_util_ratio = 0.0
        cluster.ollama_loaded_models = [{"name": "llama3.1:8b"}]
        clock.advance(70.0)
        await manager.check_idle_once()
        assert manager.state == PowerState.READY
        assert cluster.events == []

        # Everything idle -> VM stops BEFORE host
        cluster.ollama_loaded_models = []
        clock.advance(70.0)
        await manager.check_idle_once()
        await asyncio.sleep(0.2)
        assert cluster.events == ["vm_shutdown", "node_shutdown"]
        assert manager.state == PowerState.OFF

    await manager.aclose()


@pytest.mark.asyncio
async def test_wake_during_shutdown_queues_until_cooldown_finishes():
    cluster = FakeCluster()
    cluster.node_online = True
    cluster.vm_status = "running"
    cluster.ollama_ready = True
    cluster.strata_ready = True
    cluster.auto_stop_on_shutdown = False
    clock = FakeClock(1000.0)
    _, manager, _, _ = make_env(cluster, clock)
    await manager.refresh_status()

    assert await manager.trigger_sleep(force=True) is True
    await asyncio.sleep(0.03)
    assert manager.state == PowerState.SHUTTING_DOWN

    await manager.trigger_wake("10.10.0.20")
    assert cluster.wol_count == 0
    assert manager._wake_pending is True

    cluster.vm_status = "stopped"
    cluster.ollama_ready = False
    cluster.strata_ready = False
    await asyncio.sleep(0.05)
    cluster.node_online = False

    await asyncio.sleep(0.2)
    assert cluster.events == ["vm_shutdown", "node_shutdown", "wol"]
    assert cluster.wol_count == 1
    assert manager.state == PowerState.READY

    await manager.aclose()
