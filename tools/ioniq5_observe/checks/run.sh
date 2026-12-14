#!/usr/bin/env bash
# In a throwaway desktop checkout only. Arguments: path-to-tree, fresh-output-dir, baseline|candidate
set -eu
CHECKS=$(cd "$(dirname "$0")" && pwd)
TREE=$(cd "$1" && pwd)
mkdir -p "$2"
OUT=$(cd "$2" && pwd)
MODE=$3
case "$MODE" in
  baseline|candidate) ;;
  *) echo "Choose baseline or candidate" >&2; exit 2 ;;
esac
failed=0
cd "$TREE"
OBS=tools/ioniq5_observe
export PYTHONPATH="$CHECKS:$TREE/$OBS:$TREE:$TREE/opendbc_repo:${PYTHONPATH:-}"
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export PYTEST_ADDOPTS="-p no:cacheprovider -c /dev/null --noconftest"
run_tests() {
  name=$1
  shift
  code=0
  python3 "$CHECKS/desktop.py" -q --tb=short --junitxml="$OUT/$name.xml" "$@" >"$OUT/$name.log" 2>&1 || code=$?
  echo "$name pytest exit $code"
  if [ "$code" -eq 1 ]; then failed=1; fi
  if [ "$code" -gt 1 ]; then tail -12 "$OUT/$name.log"; exit "$code"; fi
}
run_tests host openpilot/selfdrive/controls/tests/test_{hkg_test_scoped,curve_centering,curve_centering_controls,lateral_startup_control,lateral_readiness,controlsd_publish}.py opendbc_repo/opendbc/car/hyundai/tests/test_steering{_touch,_handover,_handover_controller,_observations,_mode}.py
run_tests pre openpilot/selfdrive/carrot/tests/test_{pre_advisory_guard,curve_speed,route_curve,route_geometry,route_turn_preview,carrot_pre_adjust,carrot_shared_pre_adjust,osm_curve}.py
(
  cd opendbc_repo/opendbc/safety/tests/libsafety
  if [ -e libsafety.so ]; then
    echo 'Use a fresh disposable desktop checkout to avoid replacing an existing build.' >&2
    exit 2
  fi
  gcc -shared -fPIC -Wall -Werror -nostdlib -fno-builtin -std=gnu11 -Wfatal-errors -Wno-pointer-to-int-cast -I. -I../../board -I../.. safety.c -o libsafety.so
)
run_tests native opendbc_repo/opendbc/safety/tests/test_hyundai_canfd.py
if [ "$MODE" = candidate ]; then
  run_tests observer "$OBS"
  python3 -c 'import desktop, replay, sys; replay.main(sys.argv[1])' "$OUT"
  python3 "$OBS/check_web.py" "$OUT/summary.json" >"$OUT/web.log"
fi
exit "$failed"
