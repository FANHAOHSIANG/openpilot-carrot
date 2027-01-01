"""Local CarrotWeb calibration. Requires parked driver preview and short-lived device code."""
import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from aiohttp import web
from openpilot.selfdrive.vasm import ROOT, requested

HEADERS = {'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff'}
LOCK = asyncio.Lock()
SEG = re.compile(r'(?:[0-9a-fA-F]{8}--[0-9a-fA-F]{10}|[0-9]{4}-[0-9]{2}-[0-9]{2}--[0-9]{2}-[0-9]{2}-[0-9]{2})--[0-9]{1,6}')


import ipaddress
import secrets
import time
from openpilot.selfdrive.vasm.pair import PIN


def _guard(request):
  peer = request.transport.get_extra_info('peername') if request.transport else None
  sock = request.transport.get_extra_info('sockname') if request.transport else None
  if (not peer or not sock or not ipaddress.ip_address(peer[0]).is_private
      or request.host != f'{sock[0]}:{sock[1]}'
      or request.headers.get('Origin') != 'http://' + request.host
      or request.headers.get('X-VASM') != '1221'):
    raise web.HTTPForbidden(text='請直接使用 C4 的區網 IP 開啟。')
  p = request.app.get('params')
  state = request.app['dm_pair']
  if p is None or not p.get_bool('IsOffroad') or any(p.get_bool(k) for k in
      ('IsOnroad','ForceOffroad','ForceOffroadActive','ForceOffroadObserver')):
    state.clear()
    raise web.HTTPConflict(text='請結束行程，等 C4 自然進入停車狀態。')
  if not p.get_bool('IsDriverViewEnabled'):
    state.clear()
    raise web.HTTPConflict(text='請在 C4 開啟駕駛鏡頭預覽，設定期間保持開啟。')
  try:
    until, pin = PIN.read_text().split()
    if not time.monotonic() < float(until):
      raise ValueError()
  except (OSError, ValueError):
    raise web.HTTPForbidden(text='請重新開啟 C4 駕駛鏡頭預覽。')
  now = time.monotonic()
  if state.get('pin') != pin:
    state.clear()
    state['pin'] = pin
  if now < state.get('retry',0):
    raise web.HTTPTooManyRequests(text='請稍後再試。')
  if not secrets.compare_digest(request.headers.get('X-DM-Code','').encode(),pin.encode()):
    state['retry'] = now + 2
    raise web.HTTPForbidden(text='請輸入 C4 畫面的六位數字。')
  return p


def live_image():
  from msgq.visionipc import VisionIpcClient, VisionStreamType
  import cv2
  import numpy as np
  c = VisionIpcClient('camerad', VisionStreamType.VISION_STREAM_DRIVER, True)
  if not c.connect(False):
    raise ValueError()
  frame = c.recv(timeout_ms=500)
  if frame is None or not 0 <= time.monotonic_ns()-c.timestamp_eof < 500_000_000:
    raise ValueError()
  w,h,s = frame.width,frame.height,frame.stride
  buf = np.frombuffer(frame.data,np.uint8)
  y = buf[:h*s].reshape(h,s)[:,:w]
  uv = buf[frame.uv_offset:frame.uv_offset+h//2*s].reshape(h//2,s)[:,:w]
  rgb = cv2.cvtColor(np.vstack((y,uv)),cv2.COLOR_YUV2BGR_NV12)
  ok,jpg = cv2.imencode('.jpg',rgb,[cv2.IMWRITE_JPEG_QUALITY,82])
  if not ok:
    raise ValueError()
  return jpg.tobytes()


def install_model():
  import hashlib
  from urllib.request import urlopen
  from openpilot.selfdrive.vasm.engine import SHA
  url = 'https://raw.githubusercontent.com/StarPilotHQ/StarPilot/b945d4c021c48e851fd21dcbff50492036f28bf1/starpilot/assets/vision_models/v_asm_model.onnx'
  with urlopen(url, timeout=20) as f:
    raw = f.read(12*1024*1024)
  if hashlib.sha256(raw).hexdigest() != SHA:
    raise ValueError()
  return raw


def _file(root, key):
  if not isinstance(key, str) or not SEG.fullmatch(key):
    return None
  folder = root / key
  name = folder/'dcamera.hevc'
  try:
    if (folder.is_symlink() or name.is_symlink() or not name.is_file() or name.stat().st_size <= 0
        or any((folder/f).exists() for f in ('rlog.lock','dcamera.lock','dcamera.hevc.lock'))):
      return None
    return name
  except OSError:
    return None


def _index(root):
  items = []
  if root.is_dir():
    for folder in root.iterdir():
      if file := _file(root, folder.name):
        try:
          items.append((file.stat().st_mtime,folder.name))
        except OSError:
          pass
  return [s for _,s in sorted(items, reverse=True)]


def _preview(root, key):
  name = _file(root, key)
  if not name:
    raise web.HTTPNotFound(text='找不到已寫完的影片。')
  if not shutil.which('ffmpeg'):
    raise web.HTTPConflict(text='此 C4 無 ffmpeg，請改選 手機 上的 DM 原始畫格。')
  try:
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
      # Use a bounded pipe, no input URLs, thumbnails or snapshot files.
      return subprocess.run(['ffmpeg','-v','error','-threads','1','-f','hevc','-i','pipe:0',
                             '-frames:v','1','-f','image2pipe','-vcodec','mjpeg','-q:v','3','pipe:1'],
                            stdin=f, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True).stdout
  except (OSError, subprocess.SubprocessError):
    return b''


def _write(name, data):
  ROOT.mkdir(mode=0o700, exist_ok=True, parents=True)
  with tempfile.NamedTemporaryFile(dir=ROOT, delete=False, mode='wb' if isinstance(data, bytes) else 'w') as f:
    f.write(data)
  try:
    os.replace(f.name, ROOT/name)
  finally:
    Path(f.name).unlink(missing_ok=True)


def _check(config, model=False):
  from openpilot.selfdrive.vasm.engine import Detector, geometry
  geometry(config)
  if model:
    Detector(ROOT/'v_asm_model.onnx', config)


def _root():
  from openpilot.system.hardware.hw import Paths
  return Path(Paths.log_root())


async def handle(request):
  _guard(request)
  if request.content_type != 'application/json' or not request.content_length or request.content_length > 8192:
    raise web.HTTPBadRequest(text='不支援的請求。')
  try:
    data = await request.json()
  except (ValueError, UnicodeError):
    raise web.HTTPBadRequest(text='內容格式有誤。')
  if not isinstance(data, dict):
    raise web.HTTPBadRequest(text='格式錯誤。')
  async with LOCK:
    p = _guard(request)
    action = data.get('action')
    if action == 'live':
      try:
        buf = await asyncio.to_thread(live_image)
      except Exception:
        raise web.HTTPConflict(text='尚未取得即時畫面，請確認預覽已開啟後重試。')
      _guard(request)
      return web.Response(body=buf, content_type='image/jpeg', headers=HEADERS)
    if action == 'install':
      if requested(ROOT):
        raise web.HTTPConflict(text='請先關閉提示。')
      try:
        raw = await asyncio.to_thread(install_model)
      except Exception:
        raise web.HTTPConflict(text='模型下載或驗證失敗，請確認 C4 網路及 OpenCV。')
      _guard(request)
      _write('v_asm_model.onnx', raw)
      action = 'status'
    if action == 'frame':
      buf = await asyncio.to_thread(_preview, _root(), data.get('segment'))
      _guard(request)
      if not buf or not buf.startswith(b'\xff\xd8'):
        raise web.HTTPConflict(text='無法解碼，請改用 手機 的單張 DM 原始畫格。')
      return web.Response(body=buf, content_type='image/jpeg', headers=HEADERS)
    if action == 'record':
      if p.get_bool('RecordFrontLock') or type(data.get('value')) is not bool:
        raise web.HTTPConflict(text='錄影設定鎖定或輸入錯誤。')
      if data['value'] and data.get('consent') is not True:
        raise web.HTTPForbidden(text='啟用前需確認車內錄影。')
      p.put_bool('RecordFront', data['value'])
      if p.get_bool('RecordFront') != data['value']:
        raise web.HTTPConflict(text='錄影設定未寫入。')
    elif action == 'calibrate':
      if requested(ROOT) or data.get('physical') is not True:
        raise web.HTTPConflict(text='請先關閉辨識並確認車身左右。')
      cfg = data.get('config')
      try:
        if not isinstance(cfg,dict) or set(cfg) != {'left','right','width','height','coordinate_space'}:
          raise ValueError()
        await asyncio.to_thread(_check, cfg)
      except Exception:
        raise web.HTTPConflict(text='請檢查兩側範圍、原始解析度與 OpenCV 安裝。')
      _guard(request)
      _write('enabled','0')
      _write('windows.json', json.dumps(cfg, allow_nan=False))
    elif action == 'display' and type(data.get('value')) is bool:
      if data['value']:
        try:
          cfg = json.loads((ROOT/'windows.json').read_text())
          await asyncio.to_thread(_check, cfg, True)
        except Exception:
          raise web.HTTPConflict(text='模型或校正未通過預檢，維持停用。')
      _guard(request)
      _write('enabled','1' if data['value'] else '0')
    elif action != 'status':
      raise web.HTTPBadRequest(text='未知操作。')
    items = await asyncio.to_thread(_index, _root())
    _guard(request)
    return web.json_response({'record':p.get_bool('RecordFront'), 'locked':p.get_bool('RecordFrontLock'),
      'display':requested(ROOT), 'model':(ROOT/'v_asm_model.onnx').is_file(), 'segments':items,
      'calibrated':(ROOT/'windows.json').is_file()}, headers=HEADERS)


async def performance(request):
  # Numeric display-only telemetry. No camera access, tokens or setting changes.
  from openpilot.selfdrive.vasm.link import STATS, fresh
  peer = request.transport.get_extra_info('peername') if request.transport else None
  if not peer or not ipaddress.ip_address(peer[0]).is_private:
    raise web.HTTPForbidden()
  status = fresh(STATS, 3)
  return web.json_response(status if isinstance(status,dict) else {}, headers=HEADERS)


def register(app):
  app.router.add_get('/api/vasm1221/performance', performance)
  app['dm_pair'] = {}
  app.router.add_post('/api/vasm1221', handle)
