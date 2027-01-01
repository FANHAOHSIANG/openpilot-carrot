"""Read-only IONIQ 5 DM window experiment. No vehicle messages published."""
from pathlib import Path

ROOT = Path('/data/vasm1221')
STATE = Path('/dev/shm/vasm1221.json')
MAX_AGE = 300_000_000


def requested(root=None):
  if root is None:
    root = ROOT
  try:
    return ((root/'enabled').read_bytes().strip() == b'1' and
            (root/'windows.json').is_file() and (root/'v_asm_model.onnx').is_file())
  except OSError:
    return False
