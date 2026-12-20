from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("gpu_wake.proxmox")


class ProxmoxError(RuntimeError):
    pass


class ProxmoxClient:
    """Async Proxmox VE API client with automatic multi-node failover."""

    def __init__(
        self,
        endpoints: list[str],
        token_id: str,
        token_secret: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.endpoints = [ep.rstrip("/") for ep in endpoints]
        self._headers = {
            "Authorization": f"PVEAPIToken={token_id}={token_secret}",
        }
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(verify=False, timeout=10.0)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        data: dict[str, Any] | None = None,
    ) -> Any:
        last_error: Exception | None = None
        for endpoint in self.endpoints:
            url = f"{endpoint}/api2/json{path}"
            try:
                resp = await self._client.request(
                    method,
                    url,
                    headers=self._headers,
                    data=data,
                )
                if resp.status_code >= 500:
                    last_error = ProxmoxError(
                        f"{method} {url} -> HTTP {resp.status_code}: {resp.text[:200]}"
                    )
                    logger.warning("Proxmox endpoint %s returned %s for %s", endpoint, resp.status_code, path)
                    continue
                if resp.status_code >= 400:
                    raise ProxmoxError(
                        f"{method} {url} -> HTTP {resp.status_code}: {resp.text[:200]}"
                    )
                payload = resp.json()
                return payload.get("data")
            except ProxmoxError:
                raise
            except Exception as exc:
                last_error = exc
                logger.warning("Proxmox endpoint %s failed for %s: %s", endpoint, path, exc)
                continue
        raise ProxmoxError(f"All Proxmox endpoints failed for {method} {path}: {last_error}")

    async def get_node_online(self, node: str) -> bool:
        nodes = await self._request("GET", "/nodes")
        for entry in nodes or []:
            if entry.get("node") == node:
                return entry.get("status") == "online"
        return False

    async def wake_node(self, node: str) -> None:
        await self._request("POST", f"/nodes/{node}/wakeonlan")

    async def shutdown_node(self, node: str) -> None:
        await self._request("POST", f"/nodes/{node}/status", data={"command": "shutdown"})

    async def get_vm_status(self, node: str, vmid: int) -> str:
        try:
            data = await self._request("GET", f"/nodes/{node}/qemu/{vmid}/status/current")
            return str((data or {}).get("status", "unknown"))
        except ProxmoxError:
            return "unknown"

    async def start_vm(self, node: str, vmid: int) -> None:
        await self._request("POST", f"/nodes/{node}/qemu/{vmid}/status/start")

    async def shutdown_vm(self, node: str, vmid: int) -> None:
        await self._request("POST", f"/nodes/{node}/qemu/{vmid}/status/shutdown")
