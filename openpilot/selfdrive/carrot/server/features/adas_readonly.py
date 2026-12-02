"""Read previously stored CarParams only; no active vehicle diagnostics."""
import asyncio

from aiohttp import web

from openpilot.selfdrive.carrot.adas_evidence import firmware_report

def read_cached(params):
  if params is None:
    return {"ok": False, "verdict": "unknown", "reason": "Params unavailable"}
  from opendbc.car.structs import CarParams
  raw = params.get("CarParams")
  if not raw:
    return {"ok": False, "verdict": "unknown", "reason": "No stored CarParams"}
  with CarParams.from_bytes(raw) as cp:
    result = firmware_report(cp)
  return {"ok": True, "source": "stored CarParams; freshness unverified", **result}

async def api_adas_readonly(request: web.Request) -> web.Response:
  try:
    result = await asyncio.to_thread(read_cached, request.app.get("params"))
  except Exception:
    result = {"ok": False, "verdict": "unknown", "reason": "Stored CarParams unavailable or invalid"}
  return web.json_response(result, headers={"Cache-Control": "no-store"})

def register(app: web.Application) -> None:
  app.router.add_get("/api/adas_readonly", api_adas_readonly)
