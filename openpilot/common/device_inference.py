"""Physical C4 Chestnut eligibility. This module also runs inside isolated workers."""
import os
from pathlib import Path
import stat

PROFILE = Path('/data/carrot-chestnut/direct-12v')
# Confirmed nominal socket W -> GPU PPT W. Leave room below the 70% board
# cutoff for the bridge and other loads. The selected lat2v recipe uses 100 W.
DIRECT_PPT = {120: 74, 150: 95, 180: 100}


def is_c4():
  try:
    return Path('/sys/firmware/devicetree/base/model').read_text().strip('\x00').split('comma ')[-1] == 'mici'
  except (OSError, ValueError):
    return False


PHYSICAL = os.path.isfile('/TICI') or os.path.isfile('/AGNOS')
C4 = PHYSICAL and is_c4()
STANDARD_ONLY = PHYSICAL and not C4


def direct_rating():
  """Local device setting only. Never infer a socket rating from the car or a cable."""
  if not C4:
    return None
  try:
    fd = os.open(PROFILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
      meta = os.fstat(fd)
      if not stat.S_ISREG(meta.st_mode) or meta.st_uid not in (0, os.geteuid()) or meta.st_mode & 0o022:
        return None
      data = os.read(fd, 16)
      return next((w for w in DIRECT_PPT if data == f'{w}\n'.encode()), None)
    finally:
      os.close(fd)
  except OSError:
    return None
