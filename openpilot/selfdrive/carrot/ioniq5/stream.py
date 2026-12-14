"""Optional same-origin, single-viewer, read-only stream for the IONIQ 5 page."""
import asyncio
from collections import deque
import json
from threading import Event, Lock, Thread
import time
from aiohttp import web, WSMsgType

_BUSY = Lock()


def _worker(stop, queue, turn, dec):
  try:
    from .observer import read_device
    read_device(stop,queue,turn,dec)
  except Exception:
    # No raw data or device errors go to the viewer.
    stop.set()
  finally:
    _BUSY.release()


async def stream(request):
  if request.headers.get('Origin') != f'{request.scheme}://{request.host}':
    raise web.HTTPForbidden()
  if set(request.query)-{'turn','dec'} or any(v not in ('0','1') for v in request.query.values()):
    raise web.HTTPBadRequest()
  if not _BUSY.acquire(blocking=False):
    raise web.HTTPServiceUnavailable()
  ws = web.WebSocketResponse(heartbeat=12,max_msg_size=256,compress=False)
  stop, queue = Event(), deque(maxlen=1)
  started = False
  try:
    await ws.prepare(request)
    worker = Thread(target=_worker, args=(stop,queue,request.query.get('turn')=='1',request.query.get('dec')=='1'),
                    daemon=True, name='i5-observe')
    worker.start()
    started = True
    while not ws.closed and not stop.is_set():
      try:
        msg = await ws.receive(timeout=.2)
        if msg.type in (WSMsgType.CLOSE,WSMsgType.CLOSING,WSMsgType.CLOSED,WSMsgType.ERROR):
          break
        # No command protocol. Close if a client tries to send application data.
        if msg.type in (WSMsgType.TEXT,WSMsgType.BINARY):
          break
      except asyncio.TimeoutError:
        if queue:
          item = queue.pop()
          if 0 <= time.monotonic_ns()-item['tick'] <= 400_000_000:
            try:
              payload = json.dumps(item, allow_nan=False, separators=(',',':'))
            except ValueError:
              continue
            await asyncio.wait_for(ws.send_str(payload), timeout=1.)
  finally:
    stop.set()
    if not started:
      _BUSY.release()
    await ws.close()
  return ws
