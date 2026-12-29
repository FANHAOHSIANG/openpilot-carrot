"""Verify the display contract against real CarrotMan messages and SR's scene endpoint."""
from pathlib import Path
import runpy
from types import SimpleNamespace as NS

import pytest

from openpilot.selfdrive.carrot.carrot_serv import messaging
from openpilot.selfdrive.carrot.pre_display import PreFrame, live_pre, paint_pre, publish_pre, read_pre

instruments = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'server/features/sr108/scene116.py'))['instruments']


class Feed(dict):
  valid = alive = dict(carrotMan=True)
  recv_time = dict(carrotMan=1.)
  logMonoTime = dict(carrotMan=1_000_000_000)


def sample(serv, ego, cap, selected='pre'):
  event = messaging.new_message('carrotMan')
  man = event.carrotMan
  man.desiredSource, man.desiredSpeed = selected, cap
  publish_pre(serv, man, ego)
  assert (man.desiredSource, man.desiredSpeed) == (selected, cap)
  return Feed(carrotMan=man.as_reader())


@pytest.mark.parametrize('source', ['sr', 'amap'])
def test_display_contract(source):
  schedule = NS(key='exit1', tracker=NS(distance=352))
  serv = NS(external_navigation_active=source == 'amap', exit_schedule=schedule,
            carrot_navi_control=NS(speed=NS(pre_adjust_kph=60)),
            sr_exit=NS(schedule=schedule, target_kph=60, distance=352))
  assert live_pre(sample(serv, 108., 108), 1.)[1].progressPct == 0
  sm = sample(serv, 96., 93)
  frame = PreFrame(source, 352, 93, 60, 25)
  item = live_pre(sm, 1.2)
  assert item[1] == frame
  assert instruments(sm, 1.2)['preHud'] == frame._asdict()
  texts, boxes = [], []
  paint_pre(item, 1.3, lambda *a: boxes.append(a), lambda *a: texts.append(a[0]))
  assert texts == ['PRE   SR' if source == 'sr' else 'PRE   AMap', '352 m', '25%', '93', '>', '60', 'km/h']
  assert boxes[-1][2] == pytest.approx(69)
  paint_pre(item, 1.36, lambda *a: pytest.fail(), lambda *a: pytest.fail())
  assert live_pre(sm, 1.36) is None and live_pre(sm, .9) is None
  assert 'preHud' not in instruments(sm, 1.36)
  assert live_pre(sample(serv, 59., 60), 1.)[1].progressPct == 100
  schedule.key = 'exit2'
  assert live_pre(sample(serv, 90., 88), 1.)[1].progressPct == 0
  other = sample(serv, 86., 80, 'route')
  assert live_pre(other, 1.) is None and 'preHud' not in instruments(other, 1.)
  assert live_pre(sample(serv, 80., 79), 1.)[1].progressPct == 0
  schedule.tracker.distance = serv.sr_exit.distance = 801
  assert live_pre(sample(serv, 75., 72), 1.) is None


def test_no_preview_or_legacy_inference():
  assert read_pre(NS(desiredSource='pre', desiredSpeed=80)) is None
  event = messaging.new_message('carrotMan')
  event.carrotMan.desiredSource = 'pre'
  assert read_pre(event.carrotMan.as_reader()) is None
