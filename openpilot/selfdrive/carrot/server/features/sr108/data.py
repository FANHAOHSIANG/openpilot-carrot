"""Installs what the device needs to search and to calculate routes by itself: OpenStreetMap roads and addresses, and Valhalla.

The data is built from OpenStreetMap and distributed by TonyBinheWu/sunnypilot (navigation-data).
Valhalla comes from the Python package index; its checksum is part of this file, so no other program can take its place.
Nothing about the car, its position or its destinations is sent.
"""
import asyncio
import contextlib
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tarfile
import zipfile

import aiohttp


cloudlog = logging.getLogger(__name__)


def atomic_json(path, value):
  tmp = path.with_suffix('.tmp')
  tmp.write_text(json.dumps(value), encoding='utf8')
  os.replace(tmp, path)




SOURCE = os.environ.get('CARROT_NAVIGATION_DATA_URL', 'https://github.com/TonyBinheWu/sunnypilot/releases/download/navigation-data')
ENGINE = {'version': '3.9.3', 'bytes': 34904374, 'sha256': 'ae53672819129a7dbe18c097d5413cb35b289503d9d289816431955c652b1cd8',
          'url': 'https://files.pythonhosted.org/packages/22/24/1d84917eb27c89e077998fddfff2d56c45c558735abfc81fe2f120007913/' +
                 'pyvalhalla-3.9.3-cp312-abi3-manylinux_2_28_aarch64.whl'}
COUNTRY = 'taiwan'
FILES = {'roads': f'{COUNTRY}.tar', 'places': f'{COUNTRY}.places'}  # what they are called on the device
LIMIT = 2 * 1024**3
RESERVE = 1024**3
SHA = re.compile(r'[0-9a-f]{64}')


class Space(OSError):
  pass


def check_manifest(value):
  """{'built': date, 'files': {kind: {name, bytes, sha256, size}}}. bytes: as downloaded, size and sha256: unpacked."""
  if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value['built']):
    raise ValueError('build date')
  datetime.fromisoformat(value['built'])
  files = {}
  for kind in FILES:
    row = value['files'][kind]
    if (not re.fullmatch(r'[\w.-]{1,80}', row['name']) or not SHA.fullmatch(row['sha256']) or
        any(type(row[k]) is not int or not 0 < row[k] <= LIMIT for k in ('bytes', 'size'))):
      raise ValueError('manifest')
    files[kind] = {k: row[k] for k in ('name', 'bytes', 'size', 'sha256')}
  if value.get('version') != 1 or value.get('country') != COUNTRY:
    raise ValueError('manifest')
  return {'built': value['built'], 'files': files}


def unpack_engine(package, target):
  """Only the library itself, without the tools that build maps."""
  shutil.rmtree(target, ignore_errors=True)
  with zipfile.ZipFile(package) as archive:
    for item in archive.infolist():
      parts = Path(item.filename).parts
      if item.is_dir() or not parts or parts[0] not in ('valhalla', 'pyvalhalla.libs') or 'bin' in parts:
        continue
      if '..' in parts or item.filename.startswith(('/', '\\')):
        raise ValueError('path')
      path = target.joinpath(*parts)
      path.parent.mkdir(parents=True, exist_ok=True)
      with archive.open(item) as source, path.open('wb') as out:
        shutil.copyfileobj(source, out)
  if not (target / 'valhalla/__init__.py').is_file():
    raise ValueError('engine')


def check_file(kind, path):
  if kind == 'places':
    from .places import Places
    Places(path).close()
  else:
    with tarfile.open(path) as archive:  # Valhalla maps the tar itself, its index comes first
      if archive.next().name != 'index.bin':
        raise ValueError('roads')


def usable(path):
  """A search file of an earlier version is there but answers nothing."""
  try:
    check_file('places', path)
    return True
  except Exception:  # noqa: BLE001 - sqlite has errors of its own for a damaged file
    return False


class NavigationData:
  def __init__(self, root, source=SOURCE, engine=ENGINE):
    self.root, self.source, self.engine = Path(root), source, engine
    self.stage, self.received, self.total, self.task = 'idle', 0, 0, None
    self.offer = None
    self.recover()

  def recover(self):
    journal = self.root / '.rollback116.json'
    if journal.exists():
      changed = json.loads(journal.read_text())
      for kind, name in {**FILES, 'meta':'installed.json'}.items():
        if kind not in changed:
          continue
        backup = self.root / ('.' + name + '.old116')
        if backup.exists():
          os.replace(backup, self.root / name)
        elif not changed[kind]:
          (self.root / name).unlink(missing_ok=True)
      journal.unlink()

  def commit(self, files, saved):
    # Keep a rollback journal until the complete, verified pair and its metadata are installed.
    paths = {k: FILES[k] for k in files}
    paths['meta'] = 'installed.json'
    journal = self.root / '.rollback116.json'
    self.recover()
    for name in paths.values():
      (self.root / ('.' + name + '.old116')).unlink(missing_ok=True)
    atomic_json(journal, {k:(self.root / n).exists() for k,n in paths.items()})
    try:
      for kind,name in paths.items():
        original = self.root / name
        if original.exists():
          os.replace(original, self.root / ('.' + name + '.old116'))
        if kind == 'meta':
          atomic_json(original, saved)
        else:
          os.replace(self.root / ('.' + kind + '.new'), original)
      journal.unlink()
    except Exception:
      self.recover()
      raise
    for name in paths.values():
      (self.root / ('.' + name + '.old116')).unlink(missing_ok=True)

  async def manifest(self, session):
    async with session.get(f'{self.source}/navigation-{COUNTRY}.json', timeout=aiohttp.ClientTimeout(total=10)) as response:
      response.raise_for_status()
      buf = bytearray()
      async for chunk in response.content.iter_chunked(16384):
        buf.extend(chunk)
        if len(buf) > 65536:
          raise ValueError('manifest too large')
    return check_manifest(json.loads(buf))

  def differences(self, manifest):
    saved = self.saved()
    if (saved.get('built') or '') > manifest['built']:
      raise ValueError('older data')
    return {k:r for k,r in manifest['files'].items() if saved.get(k) != r['sha256']
            or not (self.root / FILES[k]).is_file() or (self.root / FILES[k]).stat().st_size != r['size']
            or k == 'places' and not usable(self.root / FILES[k])}

  async def check(self, session):
    self.offer = None
    manifest = await self.manifest(session)
    changed = await asyncio.to_thread(self.differences, manifest)
    offer = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    if changed:
      self.offer = offer
    return dict(built=manifest['built'], offer=self.offer, changed=list(changed),
                bytes=sum(row['bytes'] for row in changed.values()))

  def saved(self):
    try:
      value = json.loads((self.root / 'installed.json').read_text(encoding='utf-8'))
      return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
      return {}

  def status(self):
    saved = self.saved()
    present = {kind: (self.root / name).is_file() for kind, name in FILES.items()}
    present['places'] = present['places'] and usable(self.root / FILES['places'])
    engine = (self.root / 'lib/valhalla/__init__.py').is_file()
    size = sum((self.root / name).stat().st_size for kind, name in FILES.items() if present[kind])
    return {'stage': self.stage, 'received': self.received, 'total': self.total, 'ready': engine and all(present.values()),
            'search': present['places'], 'routes': engine and present['roads'], 'bytes': size, 'built': saved.get('built'), 'country': COUNTRY}

  def start(self, session, newer=False):
    if self.task is None or self.task.done():
      self.stage, self.received, self.total = 'downloading', 0, 0
      self.task = asyncio.create_task(self.install(session, newer))

  async def cancel(self):
    if self.task and not self.task.done():
      self.task.cancel()
      with contextlib.suppress(asyncio.CancelledError):
        await self.task
      self.stage = 'idle'

  async def install(self, session, newer=False):
    """For an update, verify the manifest again against the confirmed offer."""
    try:
      self.root.mkdir(parents=True, exist_ok=True)
      manifest = await self.manifest(session)
      if newer and self.offer != hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest():
        raise ValueError('map offer changed')
      self.offer = None
      saved = self.saved()
      files = await asyncio.to_thread(self.differences, manifest)
      engine = saved.get('engine') != self.engine['sha256'] or not (self.root / 'lib/valhalla/__init__.py').is_file()
      self.total = sum(r['bytes'] for r in files.values()) + (self.engine['bytes'] if engine else 0)
      need = sum(r['size'] for r in files.values()) + (5 * self.engine['bytes'] if engine else 0)
      if shutil.disk_usage(self.root).free < need + RESERVE:
        raise Space()
      if engine:
        await self.fetch_engine(session)
        saved['engine'] = self.engine['sha256']
        atomic_json(self.root / 'installed.json', saved)
      for kind, row in files.items():
        await self.fetch_data(session, kind, row)
        saved[kind] = row['sha256']
      saved['built'] = manifest['built']
      self.commit(files, saved)
      self.stage = 'idle'
    except Space:
      self.stage = 'space'
    except aiohttp.ClientResponseError:
      self.stage = 'unavailable'
    except Exception:  # noqa: BLE001 - zip, tar, zstandard and sqlite have errors of their own for damaged files
      cloudlog.exception('navigation data')
      self.stage = 'failed'
    finally:
      for leftover in (*self.root.glob('.*.part'), *self.root.glob('.*.new')):
        shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink(missing_ok=True)

  async def receive(self, session, url, size, write):
    """Downloads exactly size bytes and gives them to write. Goes on after a broken connection."""
    done = failures = 0
    while done < size:
      headers = {'Range': f'bytes={done}-', 'Accept-Encoding': 'identity'} if done else {'Accept-Encoding': 'identity'}
      try:
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=3600, sock_read=30)) as response:
          response.raise_for_status()
          if done and response.status != 206:
            raise ValueError('range')
          async for chunk in response.content.iter_chunked(1 << 18):
            done += len(chunk)
            if done > size:
              raise ValueError('size')
            await asyncio.to_thread(write, chunk)
            self.received += len(chunk)
            failures = 0
      except aiohttp.ClientResponseError:
        raise
      except (aiohttp.ClientError, TimeoutError):
        failures += 1
        if failures > 5:
          raise
        await asyncio.sleep(2 * failures)
      else:
        if done < size:
          raise ValueError('incomplete')

  async def fetch_engine(self, session):
    part, new = self.root / '.engine.part', self.root / '.lib.new'
    digest = hashlib.sha256()
    with part.open('wb') as out:
      await self.receive(session, self.engine['url'], self.engine['bytes'], lambda chunk: (digest.update(chunk), out.write(chunk)))
    if digest.hexdigest() != self.engine['sha256']:
      raise ValueError('checksum')
    await asyncio.to_thread(unpack_engine, part, new)
    old = self.root / '.lib-old.new'
    shutil.rmtree(old, ignore_errors=True)
    if (self.root / 'lib').exists():
      (self.root / 'lib').rename(old)
    new.rename(self.root / 'lib')

  async def fetch_data(self, session, kind, row):
    import zstandard
    new = self.root / f'.{kind}.new'
    digest, size = hashlib.sha256(), 0
    with new.open('wb') as out:
      unpack = zstandard.ZstdDecompressor(max_window_size=1 << 27).decompressobj()

      def write(chunk):
        nonlocal size
        data = unpack.decompress(chunk)
        size += len(data)
        if size > row['size']:
          raise ValueError('size')
        digest.update(data)
        out.write(data)
      await self.receive(session, f"{self.source}/{row['name']}", row['bytes'], write)
      out.flush()
      os.fsync(out.fileno())
    if not unpack.eof or unpack.unused_data or size != row['size'] or digest.hexdigest() != row['sha256']:
      raise ValueError('checksum')
    self.stage = 'verifying'
    await asyncio.to_thread(check_file, kind, new)
    self.stage = 'downloading'
