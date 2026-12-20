from __future__ import annotations

import asyncio
import logging
import time
from enum import Enum
from typing import Any, Callable

import httpx

from app.config import Settings
from app.proxmox import ProxmoxClient, ProxmoxError

logger = logging.getLogger("gpu_wake.state")


class PowerState(str, Enum):
    OFF = "off"
    WAKING_HOST = "waking_host"
    STARTING_VM = "starting_vm"
    LOADING_SERVICE = "loading_service"
    READY = "ready"
    SHUTTING_DOWN = "shutting_down"
    COOLDOWN = "cooldown"


class WakeManager:
    """Coordinates on-demand WOL, VM boot, service readiness, and idle shutdown."""

    def __init__(
        self,
        settings: Settings,
        proxmox: ProxmoxClient,
        probe_client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.proxmox = proxmox
        self._owns_probe_client = probe_client is None
        self._probe_client = probe_client or httpx.AsyncClient(verify=False, timeout=3.0)
        self._clock = clock
        self._wall_clock = wall_clock

        self.state: PowerState = PowerState.OFF
        self.node_online: bool = False
        self.vm_running: bool = False
        self.services_ready: dict[str, bool] = {h: False for h in settings.trigger_hosts}
        self.detail: str = "GPU node is sleeping"
        self.last_error: str | None = None

        self.in_flight: int = 0
        self.last_activity: float = self._clock()
        self.wake_started_at: float | None = None
        self.inhibit_indefinite: bool = False
        self.inhibit_until: float | None = None
        self.inhibit_until_wall: float | None = None

        self._wake_pending: bool = False
        self._wake_task: asyncio.Task[None] | None = None
        self._shutdown_task: asyncio.Task[None] | None = None
        self._reconcile_task: asyncio.Task[None] | None = None
        self._state_changed = asyncio.Event()
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        for task in (self._reconcile_task, self._wake_task, self._shutdown_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        if self._owns_probe_client:
            await self._probe_client.aclose()

    def start_background(self) -> None:
        if self._reconcile_task is None or self._reconcile_task.done():
            self._reconcile_task = asyncio.create_task(self._reconcile_loop())

    def _notify(self) -> None:
        self._state_changed.set()
        self._state_changed.clear()

    def is_inhibited(self) -> bool:
        if self.inhibit_indefinite:
            return True
        if self.inhibit_until is not None:
            if self._clock() < self.inhibit_until:
                return True
            self.inhibit_until = None
            self.inhibit_until_wall = None
        return False

    def set_inhibit(
        self,
        minutes: int | None = None,
        indefinite: bool = False,
        clear: bool = False,
    ) -> None:
        if clear:
            self.inhibit_indefinite = False
            self.inhibit_until = None
            self.inhibit_until_wall = None
        elif indefinite:
            self.inhibit_indefinite = True
            self.inhibit_until = None
            self.inhibit_until_wall = None
        elif minutes is not None and minutes > 0:
            self.inhibit_indefinite = False
            self.inhibit_until = self._clock() + minutes * 60.0
            self.inhibit_until_wall = self._wall_clock() + minutes * 60.0
        self._notify()

    def touch_activity(self, client_ip: str | None = None) -> None:
        if client_ip and client_ip == self.settings.gpu_host:
            return
        self.last_activity = self._clock()

    def begin_request(self, client_ip: str | None = None) -> None:
        self.in_flight += 1
        self.touch_activity(client_ip)

    def end_request(self, client_ip: str | None = None) -> None:
        self.in_flight = max(0, self.in_flight - 1)
        self.touch_activity(client_ip)

    def is_service_ready(self, host: str) -> bool:
        return bool(self.services_ready.get(host, False))

    def idle_seconds_remaining(self) -> float | None:
        if self.state != PowerState.READY:
            return None
        if self.is_inhibited() or self.in_flight > 0:
            return self.settings.idle_timeout
        elapsed = self._clock() - self.last_activity
        return max(0.0, self.settings.idle_timeout - elapsed)

    def status_snapshot(self, host: str | None = None) -> dict[str, Any]:
        elapsed = None
        if self.wake_started_at is not None and self.state in (
            PowerState.WAKING_HOST,
            PowerState.STARTING_VM,
            PowerState.LOADING_SERVICE,
            PowerState.SHUTTING_DOWN,
            PowerState.COOLDOWN,
        ):
            elapsed = round(max(0.0, self._clock() - self.wake_started_at), 1)
        inhibit_remaining = None
        if self.inhibit_until is not None and not self.inhibit_indefinite:
            inhibit_remaining = round(max(0.0, self.inhibit_until - self._clock()), 0)
        snapshot: dict[str, Any] = {
            "state": self.state.value,
            "node_online": self.node_online,
            "vm_running": self.vm_running,
            "services": dict(self.services_ready),
            "detail": self.detail,
            "error": self.last_error,
            "in_flight": self.in_flight,
            "idle_timeout": self.settings.idle_timeout,
            "idle_remaining": (
                round(self.idle_seconds_remaining(), 0)
                if self.idle_seconds_remaining() is not None
                else None
            ),
            "inhibited": self.is_inhibited(),
            "inhibit_indefinite": self.inhibit_indefinite,
            "inhibit_remaining": inhibit_remaining,
            "elapsed_seconds": elapsed,
            "wake_pending": self._wake_pending,
        }
        if host is not None:
            snapshot["service_ready"] = self.is_service_ready(host)
            snapshot["host"] = host
        return snapshot

    async def probe_service(self, host: str) -> bool:
        path = "/api/tags" if host.startswith("ollama.") else "/"
        url = f"https://{self.settings.gpu_host}{path}"
        try:
            resp = await self._probe_client.get(url, headers={"Host": host})
            if host.startswith("ollama."):
                ready = resp.status_code == 200
            else:
                ready = resp.status_code in (200, 301, 302, 303, 307, 308, 401)
        except Exception:
            ready = False
        self.services_ready[host] = ready
        return ready

    async def probe_all_services(self) -> dict[str, bool]:
        for host in self.settings.trigger_hosts:
            await self.probe_service(host)
        return dict(self.services_ready)

    async def is_gpu_busy(self) -> bool:
        # 1. Check nvidia_gpu_exporter utilization ratio (0.0 - 1.0)
        try:
            resp = await self._probe_client.get(f"http://{self.settings.gpu_host}:9835/metrics")
            if resp.status_code == 200:
                for line in resp.text.splitlines():
                    if line.startswith("#") or not line.strip():
                        continue
                    if line.startswith("nvidia_smi_utilization_gpu_ratio"):
                        parts = line.split()
                        if len(parts) >= 2:
                            util_pct = float(parts[-1]) * 100.0
                            if util_pct >= self.settings.gpu_busy_threshold:
                                logger.info("GPU busy (%.1f%% >= %.1f%%), postponing shutdown", util_pct, self.settings.gpu_busy_threshold)
                                return True
        except Exception:
            pass

        # 2. Check Ollama /api/ps for loaded models
        ollama_host = next(
            (h for h in self.settings.trigger_hosts if h.startswith("ollama.")),
            None,
        )
        if ollama_host:
            try:
                resp = await self._probe_client.get(
                    f"https://{self.settings.gpu_host}/api/ps",
                    headers={"Host": ollama_host},
                )
                if resp.status_code == 200:
                    models = resp.json().get("models") or []
                    if len(models) > 0:
                        logger.info("Ollama has %d loaded model(s), postponing shutdown", len(models))
                        return True
            except Exception:
                pass
        return False

    async def refresh_status(self) -> None:
        """Observe real cluster state (called on startup and periodically)."""
        if self.state in (
            PowerState.WAKING_HOST,
            PowerState.STARTING_VM,
            PowerState.LOADING_SERVICE,
            PowerState.SHUTTING_DOWN,
            PowerState.COOLDOWN,
        ):
            return

        try:
            online = await self.proxmox.get_node_online(self.settings.target_node)
        except ProxmoxError as exc:
            self.last_error = str(exc)
            logger.error("Failed to query Proxmox status: %s", exc)
            return

        was_off = not self.node_online
        self.node_online = online
        if not online:
            self.vm_running = False
            for h in self.services_ready:
                self.services_ready[h] = False
            self.state = PowerState.OFF
            self.detail = "GPU node is sleeping"
            self._notify()
            return

        vm_status = await self.proxmox.get_vm_status(
            self.settings.target_node, self.settings.target_vmid
        )
        self.vm_running = vm_status == "running"
        if self.vm_running:
            await self.probe_all_services()
        else:
            for h in self.services_ready:
                self.services_ready[h] = False

        if was_off:
            # Node booted externally (Proxmox UI / physical button): grant a full idle window
            logger.info("Detected external boot of %s; resetting idle timer", self.settings.target_node)
            self.last_activity = self._clock()

        if self.vm_running and any(self.services_ready.values()):
            self.state = PowerState.READY
            self.detail = "GPU node is online and ready"
        elif self.vm_running:
            self.state = PowerState.READY
            self.detail = "GPU VM is running (services starting)"
        else:
            self.state = PowerState.READY
            self.detail = "Proxmox host is online (GPU VM stopped)"
        self.last_error = None
        self._notify()

    async def trigger_wake(self, client_ip: str | None = None) -> None:
        """Start (or queue) waking proxmox + gpu VM. Safe to call concurrently."""
        async with self._lock:
            self.touch_activity(client_ip)
            self.last_error = None

            if self.state in (PowerState.SHUTTING_DOWN, PowerState.COOLDOWN):
                self._wake_pending = True
                if self.wake_started_at is None:
                    self.wake_started_at = self._clock()
                self.detail = "Finishing shutdown before waking GPU node..."
                self._notify()
                return

            if self._wake_task and not self._wake_task.done():
                return

            self.wake_started_at = self._clock()
            self._wake_task = asyncio.create_task(self._run_wake())

    async def wait_until_ready(
        self,
        host: str,
        timeout: float | None = None,
        is_disconnected: Callable[[], Any] | None = None,
    ) -> bool:
        deadline = self._clock() + (timeout if timeout is not None else self.settings.wake_timeout)
        while self._clock() < deadline:
            if self.is_service_ready(host):
                return True
            if is_disconnected is not None and await is_disconnected():
                return False
            if self.state == PowerState.OFF and not self._wake_pending and (
                self._wake_task is None or self._wake_task.done()
            ):
                return False
            remaining = max(0.05, min(0.5, deadline - self._clock()))
            try:
                await asyncio.wait_for(self._state_changed.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                pass
        return self.is_service_ready(host)

    async def _run_wake(self) -> None:
        try:
            self.last_error = None
            online = await self.proxmox.get_node_online(self.settings.target_node)
            self.node_online = online

            if not online:
                self.state = PowerState.WAKING_HOST
                self.detail = f"Sending Wake-on-LAN to {self.settings.target_node}..."
                self._notify()
                logger.info("Sending Wake-on-LAN to %s", self.settings.target_node)
                await self.proxmox.wake_node(self.settings.target_node)

                host_deadline = self._clock() + self.settings.wake_timeout
                while self._clock() < host_deadline:
                    await asyncio.sleep(self.settings.wake_poll_interval)
                    if await self.proxmox.get_node_online(self.settings.target_node):
                        self.node_online = True
                        break
                    self.detail = f"Waiting for {self.settings.target_node} to boot..."
                    self._notify()
                else:
                    raise TimeoutError(f"Timed out waiting for {self.settings.target_node} to boot")

            self.state = PowerState.STARTING_VM
            self.detail = f"Checking GPU VM ({self.settings.target_vmid})..."
            self._notify()

            vm_start_sent = False
            vm_deadline = self._clock() + self.settings.wake_timeout
            while self._clock() < vm_deadline:
                vm_status = await self.proxmox.get_vm_status(
                    self.settings.target_node, self.settings.target_vmid
                )
                if vm_status == "running":
                    self.vm_running = True
                    break
                if vm_status == "stopped" and not vm_start_sent:
                    logger.info("Starting VM %d on %s", self.settings.target_vmid, self.settings.target_node)
                    try:
                        await self.proxmox.start_vm(
                            self.settings.target_node, self.settings.target_vmid
                        )
                        vm_start_sent = True
                    except ProxmoxError as exc:
                        # on_boot may have already started the VM concurrently
                        logger.warning("start_vm returned error (may already be starting): %s", exc)
                self.detail = f"Starting GPU VM ({self.settings.target_vmid})..."
                self._notify()
                await asyncio.sleep(self.settings.wake_poll_interval)
            else:
                raise TimeoutError(f"Timed out waiting for VM {self.settings.target_vmid} to start")

            self.state = PowerState.LOADING_SERVICE
            self.detail = "GPU VM booted; waiting for LLM services to load..."
            self._notify()

            svc_deadline = self._clock() + self.settings.wake_timeout
            while self._clock() < svc_deadline:
                results = await self.probe_all_services()
                self._notify()
                if all(results.values()):
                    break
                ready_names = [h.split(".")[0] for h, ok in results.items() if ok]
                waiting_names = [h.split(".")[0] for h, ok in results.items() if not ok]
                if ready_names:
                    self.detail = f"Ready: {', '.join(ready_names)}; loading: {', '.join(waiting_names)}..."
                else:
                    self.detail = f"Loading {', '.join(waiting_names)}..."
                self._notify()
                await asyncio.sleep(self.settings.wake_poll_interval)

            self.touch_activity()
            self.state = PowerState.READY
            self.detail = "GPU node is online and ready"
            self.wake_started_at = None
            self._notify()
            logger.info("GPU node wake complete (services=%s)", self.services_ready)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Wake failed: %s", exc)
            self.last_error = str(exc)
            self.detail = f"Wake failed: {exc}"
            self.state = PowerState.READY if self.node_online else PowerState.OFF
            self.wake_started_at = None
            self._notify()

    async def trigger_sleep(self, force: bool = False) -> bool:
        """Initiate graceful VM + host shutdown. Returns False if refused."""
        async with self._lock:
            if self.state in (PowerState.OFF, PowerState.SHUTTING_DOWN, PowerState.COOLDOWN):
                return False
            if not force and (self.in_flight > 0 or self.is_inhibited()):
                return False
            if force:
                self.set_inhibit(clear=True)
            if self._wake_task and not self._wake_task.done():
                self._wake_task.cancel()
            self._shutdown_task = asyncio.create_task(self._run_shutdown())
            return True

    async def _run_shutdown(self) -> None:
        try:
            self.state = PowerState.SHUTTING_DOWN
            self.last_error = None
            for h in self.services_ready:
                self.services_ready[h] = False
            self.detail = f"Shutting down GPU VM ({self.settings.target_vmid})..."
            self._notify()

            vm_status = await self.proxmox.get_vm_status(
                self.settings.target_node, self.settings.target_vmid
            )
            if vm_status == "running":
                logger.info("Sending ACPI/agent shutdown to VM %d", self.settings.target_vmid)
                await self.proxmox.shutdown_vm(
                    self.settings.target_node, self.settings.target_vmid
                )
                vm_deadline = self._clock() + self.settings.shutdown_vm_timeout
                while self._clock() < vm_deadline:
                    await asyncio.sleep(self.settings.wake_poll_interval)
                    vm_status = await self.proxmox.get_vm_status(
                        self.settings.target_node, self.settings.target_vmid
                    )
                    if vm_status == "stopped":
                        self.vm_running = False
                        break
                else:
                    logger.warning(
                        "VM %d did not stop within %.0fs; proceeding with host shutdown",
                        self.settings.target_vmid,
                        self.settings.shutdown_vm_timeout,
                    )

            self.vm_running = False
            self.detail = f"Shutting down {self.settings.target_node}..."
            self._notify()
            logger.info("Sending shutdown command to node %s", self.settings.target_node)
            await self.proxmox.shutdown_node(self.settings.target_node)

            off_deadline = self._clock() + 180.0
            while self._clock() < off_deadline:
                await asyncio.sleep(self.settings.wake_poll_interval)
                if not await self.proxmox.get_node_online(self.settings.target_node):
                    self.node_online = False
                    break

            self.state = PowerState.COOLDOWN
            self.detail = "Waiting for network interface S5 settle..."
            self._notify()
            await asyncio.sleep(self.settings.cooldown_after_off)

            self.state = PowerState.OFF
            self.node_online = False
            self.vm_running = False
            self.detail = "GPU node is sleeping"
            self._notify()
            logger.info("GPU node %s is now offline", self.settings.target_node)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Shutdown failed: %s", exc)
            self.last_error = str(exc)
            self.detail = f"Shutdown error: {exc}"
            self.state = PowerState.READY
            self._notify()
            return

        # Honor any wake request that arrived mid-shutdown
        if self._wake_pending:
            self._wake_pending = False
            logger.info("Honoring queued wake request after shutdown cooldown")
            await self.trigger_wake()

    async def check_idle_once(self) -> None:
        await self.refresh_status()
        if self.state != PowerState.READY or not self.node_online:
            return
        if self.in_flight > 0 or self.is_inhibited():
            return
        if self._clock() - self.last_activity < self.settings.idle_timeout:
            return
        if self.vm_running and await self.is_gpu_busy():
            self.touch_activity()
            return
        logger.info("Idle timeout (%.0fs) reached; initiating graceful shutdown", self.settings.idle_timeout)
        await self.trigger_sleep(force=False)

    async def _reconcile_loop(self) -> None:
        while True:
            try:
                await self.check_idle_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Error in reconcile loop")
            await asyncio.sleep(self.settings.poll_interval)
