from aiohttp import web

from . import (
  adas_readonly,
  assistant_connection,
  assistant_drive,
  assistant_settings,
  assistant_tools,
  bluetooth,
  carrot_navi,
  cars,
  dashcam,
  egpu_model,
  intro,
  mapbox_tokens,
  navigation,
  obd_diag,
  params,
  screenrecord,
  settings,
  setting_favorites,
  setting_popular_values,
  setting_profiles,
  ssh_keys,
  static,
  stream,
  support_terminal,
  system,
  terminal,
  tools,
  vision_diag,
  vision_test,
  web_sound,
  web_settings,
  ws,
  xiaoge,
)


def register_all(app: web.Application) -> None:
  from .. import driving_models
  driving_models.register(app)
  from . import forced_offroad
  forced_offroad.register(app)
  adas_readonly.register(app)
  assistant_connection.register(app)
  assistant_drive.register(app)
  assistant_settings.register(app)
  assistant_tools.register(app)
  bluetooth.register(app)
  obd_diag.register(app)
  static.register(app)
  intro.register(app)
  carrot_navi.register(app)
  stream.register(app)
  support_terminal.register(app)
  ws.register(app)
  settings.register(app)
  params.register(app)
  setting_favorites.register(app)
  setting_popular_values.register(app)
  setting_profiles.register(app)
  web_settings.register(app)
  ssh_keys.register(app)
  cars.register(app)
  system.register(app)
  terminal.register(app)
  dashcam.register(app)
  egpu_model.register(app)
  screenrecord.register(app)
  tools.register(app)
  xiaoge.register(app)
  mapbox_tokens.register(app)
  navigation.register(app)
  vision_test.register(app)
  vision_diag.register(app)
  web_sound.register(app)

  # Keep the existing SR, settings and navigation routes. The cockpit has its own entry points.
  from . import cab, clips, cockpit_navigation, driving_screen, environment_model, parking_scene, scene_map, vehicle_info, vehicle_settings
  environment_model.register(app)
  vehicle_info.register(app)
  cab.register(app)
  clips.register(app)
  parking_scene.register(app)
  scene_map.register(app)
  vehicle_settings.register(app)
  cockpit_navigation.register(app)
  app.router.add_get("/api/driving-screen/frame", driving_screen.driving_frame, allow_head=False)
