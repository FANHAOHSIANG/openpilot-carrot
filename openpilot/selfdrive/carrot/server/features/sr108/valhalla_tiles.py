"""Decode the local Valhalla 3.9.3 graph's MVT edges for the isolated N16 replay.

See valhalla/valhalla docs/docs/api/tile.md, valhalla/loki/tiles.h and
valhalla/baldr/graphconstants.h at tag 3.9.3. No remote tile source.
"""
import sys

from openpilot.selfdrive.navigation.renderer import MapRenderer
from openpilot.selfdrive.navigation.vector_tile import Road, fields, integers, decode_lines, unzigzag

from .offline_route import network

CLASSES = ('motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'unclassified', 'residential', 'service')
ATTRS = ['edge.access_forward', 'edge.access_backward', 'edge.use', 'edge.bridge', 'edge.tunnel']


def numeric(raw):
  for n, w, value in fields(raw):
    if w == 0 and n in (4, 5, 6, 7):
      return unzigzag(value) if n == 6 else value
  return None


def edges(tile):
  for n, wire, layer in fields(tile):
    if n != 3 or wire != 2:
      continue
    items = list(fields(layer))
    if (1, 2, b'edges') not in items:
      continue
    extent = next((v for k, w, v in items if k == 5 and w == 0), 4096)
    if not 1 <= extent <= 65536:
      raise ValueError('invalid tile extent')
    keys = [v.decode() for k, w, v in items if k == 3 and w == 2]
    values = [numeric(v) for k, w, v in items if k == 4 and w == 2]
    for k, w, feature in items:
      if k != 2 or w != 2:
        continue
      attrs, geometry = [], []
      shape = 0
      for field, encoding, data in fields(feature):
        if field == 3:
          shape = data
        elif field in (2, 4):
          (attrs if field == 2 else geometry).extend(integers(data) if encoding == 2 else [data])
      if shape != 2:
        continue
      props = {keys[a]: values[b] for a, b in zip(attrs[::2], attrs[1::2], strict=True)}
      forward = bool((props.get('access:fwd') or 0) & 1)
      backward = bool((props.get('access:bwd') or 0) & 1)
      rc, use = props.get('road_class'), props.get('use')
      if not (forward or backward) or rc not in range(8) or use not in range(13) or use == 7:
        continue
      detail = CLASSES[rc]
      if use in (1, 2) and rc <= 4:
        detail += '_link'
      elif use == 3:
        detail = 'track'
      elif use in (4, 5, 6, 8, 11):
        detail = 'service'
      for line in decode_lines(geometry):
        if len(line) >= 2:
          yield Road(line, 'minor_road', extent, detail, bool(props.get('tunnel')), bool(props.get('bridge')), forward != backward)


class ValhallaRenderer(MapRenderer):
  # v3.9.3 defaults: all eight road classes at z14. z15 is overzoom.
  min_zoom = max_zoom = 14

  def __init__(self, root):
    archive = network(root)
    if archive is None:
      raise ValueError('missing local SR108 road network')
    sys.path.insert(0, str(root / 'lib'))
    try:
      from valhalla import Actor, get_config
    finally:
      sys.path.pop(0)
    self.actor = Actor(get_config(tile_extract=str(archive), tile_dir='', verbose=False))
    super().__init__(self)

  def _load_decoded_roads(self, x, y):
    raw = self.actor.tile({'tile': {'x': x, 'y': y, 'z': self.zoom}, 'generalize': 1.,
                           'tile_options': {'exclude_layers': ['nodes', 'shortcuts', 'access_restrictions']},
                           'filters': {'action': 'include', 'attributes': ATTRS}})
    return list(edges(raw)) if raw else None
