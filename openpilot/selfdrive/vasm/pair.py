"""Short-lived code visible only in the parked C4 driver preview."""
import os
import secrets
import tempfile
import time
from pathlib import Path

PIN = Path('/dev/shm/vasm-pair-code')


def show(dialog, rl, rect):
  try:
    now = time.monotonic()
    if now >= getattr(dialog, '_dm_expiry', 0):
      code = f'{secrets.randbelow(1000000):06d}'
      with tempfile.NamedTemporaryFile('w', dir=PIN.parent, delete=False) as f:
        f.write(f'{now+120} {code}')
      os.replace(f.name, PIN)
      dialog._dm_code = code
      dialog._dm_expiry = now + 120
    x, y = int(rect.x + rect.width / 2)-106, int(rect.y)+6
    rl.draw_rectangle(x,y,212,35,rl.Color(0,0,0,210))
    rl.draw_text('DM WEB  '+dialog._dm_code,x+9,y+5,24,rl.WHITE)
  except (OSError, AttributeError, TypeError):
    return
