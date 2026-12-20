from __future__ import annotations

import asyncio
import logging
import signal

import uvicorn

from app.config import Settings
from app.control import create_control_app
from app.proxmox import ProxmoxClient
from app.proxy import create_proxy_app
from app.state import WakeManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("gpu_wake.main")


async def run() -> None:
    settings = Settings.from_env()
    proxmox = ProxmoxClient(
        endpoints=settings.pve_endpoints,
        token_id=settings.pve_token_id,
        token_secret=settings.pve_token_secret,
    )
    manager = WakeManager(settings=settings, proxmox=proxmox)
    proxy_app = create_proxy_app(manager)
    control_app = create_control_app(manager)

    await manager.refresh_status()
    manager.start_background()

    proxy_server = uvicorn.Server(
        uvicorn.Config(
            proxy_app,
            host="0.0.0.0",
            port=settings.proxy_port,
            log_level="info",
            access_log=True,
        )
    )
    control_server = uvicorn.Server(
        uvicorn.Config(
            control_app,
            host="0.0.0.0",
            port=settings.control_port,
            log_level="info",
            access_log=False,
        )
    )

    # Install shared signal handlers (uvicorn's default overrides would clash between two servers)
    proxy_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    control_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    loop = asyncio.get_running_loop()

    def _stop() -> None:
        logger.info("Shutdown signal received")
        proxy_server.should_exit = True
        control_server.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _stop)

    logger.info(
        "Starting gpu_wake proxy on :%d and control UI on :%d (target=%s vm=%d hosts=%s)",
        settings.proxy_port,
        settings.control_port,
        settings.target_node,
        settings.target_vmid,
        ",".join(settings.trigger_hosts),
    )
    try:
        await asyncio.gather(proxy_server.serve(), control_server.serve())
    finally:
        await manager.aclose()
        await proxy_app.state.upstream_client.aclose()
        await proxmox.aclose()


if __name__ == "__main__":
    asyncio.run(run())
