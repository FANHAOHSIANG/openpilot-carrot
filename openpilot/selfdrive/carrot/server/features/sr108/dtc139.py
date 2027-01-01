"""One explicit, paired, stationary fault-code read through the existing obdd queue."""
import asyncio
import re
import time

from .obd139 import _read

_ECUS = {'BMS': 0x7E4, 'MCU': 0x7E3, 'VCU': 0x7E2, 'FR_RDR': 0x7D0,
         'ADAS': 0x730, 'ICCU': 0x7E5, 'BDC': 0x7A0}
_INTERVAL = 3.


def _codes(reply):
  if not isinstance(reply, dict) or reply.get('ok') is not True:
    return None
  # obdd returns the availability byte, followed by four-byte records.
  text = reply.get('hex')
  if not isinstance(text, str) or len(text) > 1026 or not re.fullmatch(r'[0-9A-F]{2}(?:[0-9A-F]{8})*', text):
    return None
  rows = reply.get('decoded', {}).get('dtcs')
  if not isinstance(rows, list) or len(rows) != (len(text)-2)//8:
    return None
  out = []
  for row in rows:
    if not isinstance(row, dict):
      return None
    code, ftb, status = row.get('code'), row.get('ftb'), row.get('status')
    if not (isinstance(code, str) and re.fullmatch(r'[PCBU][0-3][0-9A-F]{3}', code) and
            all(isinstance(x, str) and re.fullmatch(r'[0-9A-F]{2}', x) for x in (ftb, status))):
      return None
    out.append([code, ftb, status])
  return out


class FaultReader:
  def __init__(self):
    self.next_read = 0.
    self.lock = asyncio.Lock()

  async def read(self, app, req, parked):
    module = req.get('module')
    result = dict(state='unavailable', module='', codes=[])
    if type(module) is not str or module not in _ECUS:
      return result
    result['module'] = module
    if req.keys() != {'op', 'id', 'module'} or req['op'] != 'dtc139' or type(req['id']) is not int:
      return result
    if self.lock.locked() or time.monotonic() < self.next_read:
      return dict(result, state='busy')
    async with self.lock:
      try:
        if not parked():
          return dict(result, state='park')
        from .. import obd_diag
        params = app.get('params')
        lock = app.get(obd_diag.LOCK)
        if params is None or lock is None:
          return result
        if lock.locked():
          return dict(result, state='busy')
        async with lock:
          self.next_read = time.monotonic() + _INTERVAL
          live = await asyncio.to_thread(_read, params)
          if not live or not live[1] or not live[2] or not 0 <= time.monotonic()*1000 - live[0] < 3500:
            return result
          # Never queue behind a concurrent diagnostic request. Verify the
          # server's own vehicle state both at dispatch and on receipt.
          if not parked():
            return dict(result, state='park')
          reply = await obd_diag.ask(_ECUS[module], '1902FF')
          if not parked():
            return dict(result, state='park')
          codes = _codes(reply)
          if codes is not None:
            return dict(result, state='ok', codes=codes)
      except Exception:
        pass  # Optional service missing, refused, timed out or malformed.
    return result
