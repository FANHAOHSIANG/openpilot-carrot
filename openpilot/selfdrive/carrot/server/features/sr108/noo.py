"""Isolated SR108 route -> Carrot message fields -> N16 navigation tensors. No publishers."""
from bisect import bisect_left
from dataclasses import asdict, dataclass
import math

import numpy as np

from openpilot.common.big_model_catalog import model_spec
from openpilot.selfdrive.modeld.jetlink.contracts import ModelSpec, validate_model_spec
from openpilot.selfdrive.modeld.jetlink.inputs import fill_inputs
from openpilot.selfdrive.navigation.helpers import NavigationInputTracker, valhalla_type
from openpilot.selfdrive.navigation.odin import encode_nav_instruction
from openpilot.selfdrive.navigation.renderer import Position
from openpilot.selfdrive.navigation.route import RouteTracker

from . import valid_xy


@dataclass(frozen=True)
class Maneuver:
  type: str
  modifier: str
  distance: float


def finite(value):
  return type(value) in (float, int) and math.isfinite(value)


def n16_spec():
  spec = ModelSpec.from_dict(model_spec('n16'))
  validate_model_spec(spec)
  if spec.packed_shapes.get('nav_map') != (1, 1, 256, 256) or spec.packed_shapes.get('navigation') != (1, 47):
    raise ValueError('N16 contract changed')
  return spec


class Replay:
  """One immutable route generation. Destroy it on a replan or stop."""
  def __init__(self, plan, generation, renderer=None):
    path, steps = plan['path'], plan['steps']
    if type(generation) is not int or not 0 < generation < 2**64:
      raise ValueError('invalid route generation')
    if not 2 <= len(path) <= 65000 or not all(map(valid_xy, path)) or not 2 <= len(steps) <= 2048:
      raise ValueError('invalid SR108 geometry')
    if (steps[0]['type'], steps[0]['at'], steps[-1]['type'], steps[-1]['at']) != ('depart', 0, 'arrive', len(path)-1):
      raise ValueError('incomplete plan')
    self.track = RouteTracker(path)
    if np.any(np.diff(self.track.distance) <= 0):
      raise ValueError('duplicate coordinates')
    self.steps = []
    self.at = []
    previous = -1
    for step in steps:
      i, kind, modifier = step['at'], step['type'], step.get('modifier', '')
      if (type(i) is not int or not previous <= i < len(path) or not isinstance(kind, str) or
          not isinstance(modifier, str) or not finite(step['seconds']) or step['seconds'] < 0):
        raise ValueError('invalid step')
      if kind not in ('depart', 'arrive') and valhalla_type(kind, modifier) is None and kind not in ('notification', 'merge'):
        raise ValueError('unsupported maneuver')
      if kind in ('turn', 'end of road', 'fork', 'off ramp', 'on ramp') and modifier not in (
          'left', 'slight left', 'sharp left', 'right', 'slight right', 'sharp right', 'uturn', 'straight'):
        raise ValueError('ambiguous direction')
      previous = i
      self.at.append(float(self.track.distance[i]))
      self.steps.append((kind, modifier, step['seconds']))
    if any(kind in ('depart', 'arrive') for kind, _, _ in self.steps[1:-1]):
      raise ValueError('unexpected intermediate boundary')
    self.remaining = np.cumsum([s[2] for s in self.steps][::-1])[::-1]
    self.generation = generation
    self.encoder = NavigationInputTracker()
    self.renderer = renderer
    self.last = None
    self.ended = False
    self.spec = n16_spec()

  def nav_route(self):
    # Keep geometry complete for local rendering. No decimation for transport.
    return {'carrotRouteId': self.generation,
            'coordinates': [{'longitude': float(x), 'latitude': float(y)} for x, y in self.track.route]}

  def _skip(self, reason):
    self.encoder.reset()
    return {'status': reason, 'generation': self.generation, 'map_valid': False}, {}

  def frame(self, point, now, fix_time, speed=0.):
    if self.ended:
      return self._skip('ended')
    if not finite(now) or (self.last is not None and now <= self.last):
      return self._skip('clock')
    self.last = now
    if not finite(fix_time) or not 0 <= now - fix_time < 2 or not valid_xy(point) or not finite(speed) or speed < 0:
      return self._skip('fix')
    pose = self.track.update_pose(*point, max_distance=25.)
    if pose is None:
      return self._skip('off_route')
    progress = float(self.track.progress)
    if self.at[-1] - progress <= 2:
      self.ended = True
      return self._skip('arrived')
    i = bisect_left(self.at, progress, lo=1)
    turns = [Maneuver(*self.steps[j][:2], self.at[j] - progress) for j in range(i, min(i+8, len(self.steps)))]
    turn = turns[0]
    fraction = turn.distance / max(.001, self.at[i] - self.at[i-1])
    seconds = float(self.remaining[i] + fraction * self.steps[i-1][2])
    instruction = dict(maneuverType=turn.type, maneuverModifier=turn.modifier, maneuverDistance=turn.distance,
                       distanceRemaining=self.at[-1]-progress, timeRemaining=seconds, timeRemainingTypical=seconds,
                       allManeuvers=[asdict(t) for t in turns])
    lon, lat, bearing = pose
    image = self.renderer.render(Position(lat, lon, bearing), self.track.route) if self.renderer else None
    mapped = image is not None and image.valid
    command = self.encoder.update(turns, 0., now, speed, nav_map_valid=mapped)
    k_command = encode_nav_instruction(turn.type, turn.modifier, turn.distance, distance_mode='log1p', include_destination=True)
    fields = {k: np.zeros(shape, np.float32) for k, shape in self.spec.packed_shapes.items()}
    # Exercise the actual C4 input packer. Non-navigation fields are placeholders and never exported.
    inputs = {'navigation': command, 'desire_pulse': np.zeros(8, np.float32),
              'traffic_convention': fields['traffic_convention'], 'action_t': fields['action_t']}
    if mapped:
      inputs['nav_map'] = image.image
    fill_inputs(fields, inputs, np.zeros(8, np.float32))
    tensors = {'navigation': fields['navigation'], 'k_navigation': k_command}
    if mapped:
      tensors['nav_map'] = fields['nav_map']
    return dict(status='paired' if mapped else 'command_only', generation=self.generation, map_valid=mapped,
                navInstructionCarrot=instruction, command=int(command[:-1].argmax()) if command[:-1].any() else None,
                distance_m=round(float(command[-1])*100, 1) if command[:-1].any() else None), tensors
