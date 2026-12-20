from __future__ import annotations

import os
from dataclasses import dataclass, field


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    pve_endpoints: list[str]
    pve_token_id: str
    pve_token_secret: str
    target_node: str = "proxmox"
    target_vmid: int = 302
    gpu_host: str = "10.10.5.102"
    trigger_hosts: list[str] = field(
        default_factory=lambda: [
            "strata.local-dmz.courgettes.club",
            "ollama.local-dmz.courgettes.club",
        ]
    )
    idle_timeout: float = 1800.0
    wake_timeout: float = 360.0
    shutdown_vm_timeout: float = 180.0
    cooldown_after_off: float = 15.0
    gpu_busy_threshold: float = 10.0
    poll_interval: float = 15.0
    wake_poll_interval: float = 2.0
    proxy_port: int = 8080
    control_port: int = 8081

    @classmethod
    def from_env(cls) -> Settings:
        endpoints = _split_csv(os.environ.get("PVE_ENDPOINTS", "https://10.10.0.101:8006"))
        triggers = _split_csv(
            os.environ.get(
                "TRIGGER_HOSTS",
                "strata.local-dmz.courgettes.club,ollama.local-dmz.courgettes.club",
            )
        )
        return cls(
            pve_endpoints=endpoints,
            pve_token_id=os.environ["PVE_TOKEN_ID"],
            pve_token_secret=os.environ["PVE_TOKEN_SECRET"],
            target_node=os.environ.get("TARGET_NODE", "proxmox"),
            target_vmid=int(os.environ.get("TARGET_VMID", "302")),
            gpu_host=os.environ.get("GPU_HOST", "10.10.5.102"),
            trigger_hosts=triggers,
            idle_timeout=float(os.environ.get("IDLE_TIMEOUT", "1800")),
            wake_timeout=float(os.environ.get("WAKE_TIMEOUT", "360")),
            shutdown_vm_timeout=float(os.environ.get("SHUTDOWN_VM_TIMEOUT", "180")),
            cooldown_after_off=float(os.environ.get("COOLDOWN_AFTER_OFF", "15")),
            gpu_busy_threshold=float(os.environ.get("GPU_BUSY_THRESHOLD", "10")),
            poll_interval=float(os.environ.get("POLL_INTERVAL", "15")),
            wake_poll_interval=float(os.environ.get("WAKE_POLL_INTERVAL", "2")),
            proxy_port=int(os.environ.get("PROXY_PORT", "8080")),
            control_port=int(os.environ.get("CONTROL_PORT", "8081")),
        )
