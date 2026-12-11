import os
from pathlib import Path

JETLINK_WIFI_PARAM = 'JetlinkWifiEnabled'
MODE_FILE = Path('/data/jetlink-transport')


def transport_mode(environ=None, config_path=None, *, wifi_enabled=None):
  """Resolve the service override, C4 preference and legacy mode file."""
  environ = os.environ if environ is None else environ
  if 'JETLINK_TRANSPORT' in environ:
    value = environ['JETLINK_TRANSPORT']
  elif wifi_enabled is True:
    value = 'wifi'
  else:
    try:
      value = (MODE_FILE if config_path is None else Path(config_path)).read_text().strip()
    except FileNotFoundError:
      value = 'auto'
    if wifi_enabled is False and value == 'wifi':
      value = 'auto'
  if value not in ('auto', 'usb', 'android', 'ios', 'wifi'):
    raise ValueError(f'Jetlink transport (JETLINK_TRANSPORT or {config_path or MODE_FILE}) must be auto, usb, android, ios or wifi, not {value!r}')
  return value
