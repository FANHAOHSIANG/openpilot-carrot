"""Device-boot selection for modeld. No network or model compilation in the driving loop."""
import os
import time

from openpilot.common import big_model_catalog as library, sunny_models as choices
from openpilot.selfdrive.modeld.driving_contract import validate_output

BUNDLED_SCARAB = 'scarab-bundled-1.0'


def _close(model):
  if hasattr(model, 'close'):
    try:
      model.close()
    except Exception:
      from openpilot.common.swaglog import cloudlog
      cloudlog.exception('Failed to dispose selected model')


class SelectedModel:
  """Isolate faults in a selected model. A failed frame is never reused for fallback."""
  def __init__(self, model, key, standby=None):
    self.model, self.key, self.standby = model, key, standby
    self.speed_sm = None
    self.vision_only = True

  def __getattr__(self, name):
    return getattr(self.model, name)

  def _fail(self):
    _close(self.model)
    if self.standby is None:
      return False
    from openpilot.common.swaglog import cloudlog
    cloudlog.exception('Selected internal model failed, switching to warm CD210 on a fresh frame')
    self.model, self.key, self.standby = self.standby, 'cd210', None
    self.speed_sm = None
    return True

  def reset(self):
    try:
      self.model.reset()
    except Exception:
      if not self._fail():
        raise

  def run(self, bufs, transforms, inputs, prepare_only):
    try:
      if self.speed_sm is not None:
        from openpilot.selfdrive.modeld.sunny_context import speed_input
        self.speed_sm.update(0)
        inputs['speed_limit'] = speed_input(self.speed_sm, time.monotonic_ns(), self.speed_width, vision_only=self.vision_only)
      result = self.model.run(bufs, transforms, inputs, prepare_only)
      if result is not None and self.key != 'cd210':
        validate_output(result)
      return result
    except Exception:
      if not self._fail():
        raise
      return None


def set_speed_context(candidates, CP, params, submaster):
  widths = {getattr(model, 'speed_width', 0) for model in candidates}
  if not any(widths):
    return
  from openpilot.selfdrive.carrot.radar import effective_radar_track_mode
  # Match Carrot's planner and never supply disabled or stale radar tracks.
  radar = 162 in widths and effective_radar_track_mode(CP.brand, CP.radarUnavailable, params.get_int('EnableRadarTracks')) >= 1
  sm = submaster(['navInstructionCarrot', 'navInstruction'] + (['liveTracks'] if radar else []))
  for model in candidates:
    if getattr(model, 'speed_width', 0):
      model.speed_sm, model.vision_only = sm, not radar


class DrivePlan:
  def __init__(self):
    self.status = choices.DriveStatus()
    self.status.report('loading')
    self.profile = choices.drive_selection()
    self.small = self.profile['small'] if self.profile else 'cd210'
    self.internal_only = bool(self.profile and self.profile['primary'] == 'internal')
    self.large = self.profile['large'] if self.profile else library.effective_id()
    spec = choices.jetlink_spec(self.profile)
    self.sunny_big = self.large if self.profile and self.profile['primary'] == 'auto' and self.large in choices.catalog() else None
    self.legacy = not self.internal_only and not self.sunny_big and not spec and (not self.profile or self.large == library.effective_id())
    self.jetlink_sha = spec['sha256'] if spec else None
    if self.profile and self.legacy:
      try:
        # Auto + external Springbock may have selected the signed PX graph
        # at boot. Match jetlinkd's frozen pin, never the peer's offered SHA.
        px = library.parallax_profile() if self.large == 'springbock' and self.profile['primary'] == 'auto' else None
        if px and px == library.signed_parallax():
          self.jetlink_sha = px['model']['sha256']
        else:
          self.jetlink_sha = library.model_spec(self.large)['sha256']
      except (OSError, ValueError, KeyError, TypeError):
        # No JetLink handoff without a pinned identity. USB has its own manifest.
        self.jetlink_sha = None
    self.jetlink_resident = spec is not None
    self.jetlink = self.jetlink_resident or (self.legacy and (not self.profile or bool(self.jetlink_sha)))
    self.last_source = None

  def external_path(self, compiled_path):
    if not self.legacy:
      return None
    path = compiled_path()
    if path is not None and self.profile:
      from openpilot.selfdrive.modeld.big_model import selected_manifest
      manifest = selected_manifest()
      if manifest is None or manifest.sha256 != library.available()[self.large]['egpu']['sha256']:
        return None
    return path

  def external_ready(self, path):
    if self.sunny_big:
      return choices.model_file(self.sunny_big).is_file()
    return path is not None

  @staticmethod
  def _sunny(camera, key, paired):
    if choices.requires_camera_pair(key) and not paired:
      raise ValueError('Selected model requires distinct, synchronized road and wide cameras')
    from openpilot.selfdrive.modeld.sunny_runner import SunnyModelState
    return SunnyModelState(camera.width, camera.height, key)

  def load_big(self, camera, paired):
    return SelectedModel(self._sunny(camera, self.sunny_big, paired), self.sunny_big)

  def load_small(self, camera, paired, external_loaded, constructor):
    # Always keep a native fallback, including when both selected workers fail.
    bundled = not self.profile and paired and not os.getenv('BIG_INTO_SMALL')
    standby = external_loaded or bundled or self.small != 'cd210'
    stock = constructor(camera.width, camera.height, False, enable_shadow=not standby)
    if standby:
      from openpilot.selfdrive.modeld.internal_model_warmup import warm_internal_model_from_camera
      warm_internal_model_from_camera(stock, camera)
    if self.small == 'cd210' and not bundled:
      return stock
    candidate = None
    try:
      if bundled:
        from openpilot.common.swaglog import cloudlog
        from openpilot.selfdrive.modeld.helpers import SCARAB_PKL
        candidate = constructor(camera.width, camera.height, False, SCARAB_PKL, enable_shadow=False)
        if external_loaded:
          warm_internal_model_from_camera(candidate, camera)
        cloudlog.info("Internal driving model: Scarab (openpilot 1.0, bundled)")
        return SelectedModel(candidate, BUNDLED_SCARAB, stock)
      if self.small in choices.catalog():
        # Worker startup runs its own camera-specific warmup and resets history.
        candidate = self._sunny(camera, self.small, paired)
      else:
        path = choices.compiled_internal(self.small)
        candidate = constructor(camera.width, camera.height, False, path, enable_shadow=False)
        warm_internal_model_from_camera(candidate, camera)
      return SelectedModel(candidate, self.small, stock)
    except Exception:
      from openpilot.common.swaglog import cloudlog
      cloudlog.exception('Selected internal model unavailable, using CD210')
      _close(candidate)
      return stock

  def source(self, model, internal):
    if model is not internal and getattr(model, 'active', False) is True and hasattr(model, 'spec'):
      return self.large if self.jetlink_sha == model.spec.sha256 else 'jetlink-' + model.spec.sha256[:12]
    if model is internal or getattr(model, 'small', model) is internal:
      return internal.key if isinstance(internal, SelectedModel) else 'cd210'
    return self.large if self.profile else 'egpu-' + self.large

  def published(self, source, valid):
    if not valid:
      self.status.report('loading')
      return
    if self.profile and source != (self.small if self.internal_only else self.large):
      reason = 'external unavailable' if source == self.small else 'selected model unavailable'
      self.status.report('fallback', source, reason)
    else:
      self.status.report('running', source)
