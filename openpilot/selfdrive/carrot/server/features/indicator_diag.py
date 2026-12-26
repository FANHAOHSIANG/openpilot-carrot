"""C4 Web read-only indicator timeline; no command endpoints."""
import asyncio
from pathlib import Path
import threading

from aiohttp import web

from ..config import CARROT_STATE_DIR
from ..indicator_observer import Monitor


def register(app: web.Application) -> None:
  monitor = Monitor(Path(CARROT_STATE_DIR) / "indicator-events-v1.json")

  stop = threading.Event()
  worker = None

  async def start(application):
    nonlocal worker
    worker = threading.Thread(target=monitor.run, args=(stop, application.get("params")), name="indicator-rx", daemon=True)
    worker.start()

  async def cleanup(application):
    stop.set()
    if worker is not None:
      await asyncio.to_thread(worker.join, 2)

  async def status(request):
    return web.json_response(monitor.status(), headers={"Cache-Control": "no-store"})

  async def history(request):
    return web.json_response({"events": monitor.history}, headers={"Cache-Control": "no-store"})

  app.on_startup.append(start)
  app.on_cleanup.append(cleanup)
  app.router.add_get("/api/indicator-diag", status)
  app.router.add_get("/api/indicator-diag/events", history)
