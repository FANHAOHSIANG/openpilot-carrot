# SR 108 offline navigation
Adapted from TonyBinheWu/sunnypilot, carrot-cockpit-tw-v0.8.8, commit fa9ac3bd88a11689bb452e1d2b301847c5fb3654 (MIT, see LICENSE).
Based on navigation/places.py, navd/offline_route.py and carrot/server/features/navigation_data.py.
https://github.com/TonyBinheWu/sunnypilot/tree/carrot-cockpit-tw-v0.8.8
Taiwan routing and places data © OpenStreetMap contributors under ODbL 1.0. https://www.openstreetmap.org/copyright
https://github.com/TonyBinheWu/sunnypilot/releases/tag/navigation-data
Valhalla https://github.com/valhalla/valhalla (MIT). pyvalhalla 3.9.3 is fetched separately on request.

## Taiwan SR 108
Pair with Carrot Bridge SR 108 on a trusted private LAN. Enter the local C4 IP, open search, and confirm the download while parked. Data and the checksum-pinned ARM64 engine are stored separately under /data/media/0/carrot/sr108. Allow at least 1.6 GB free. The web server exposes only status, installer, local text search, route choices and route geometry through /ws/sr108. This endpoint has no device authentication. Use an isolated trusted network. It never writes NavDestination or publishes a driving command. The client handles active guidance and rerouting. No traffic data.

Run the offline test with SR108_TEST_DATA pointing to a folder containing taiwan.places, taiwan.tar and lib/valhalla for the current architecture.

    python -m unittest openpilot.selfdrive.carrot.server.features.sr108.test_service
