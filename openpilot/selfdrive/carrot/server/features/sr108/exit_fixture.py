"""Exercise the advisory boundary independently of a car, controls or network."""
from types import SimpleNamespace as Obj
from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control

class Bus(dict):
  pass


def sample(i, target=90):
  t = (10+i)*10**9

  def part(**data):
    return Obj(meta=Obj(present=True, sequence=i+1, sourceTimestampMillis=t//10**6,
                        receivedMonoTimeNanos=t-1_000_000), **data)

  nav = Obj(schemaVersion=1, connected=True, sessionId='a',
            speed=part(roadLimitValid=True, roadLimitKph=110, preAdjustValid=True,
                       preAdjustDeadlineMonoTimeNanos=t+10**9, preAdjustKph=target),
            guidanceCurrent=Obj(meta=Obj(present=False)),
            guidanceNext=part(roadName='東交流道', nearDirection='東交流道', mainText='轉入東交流道',
                              turnType=101, distanceM=850-i*30),
            laneCurrent=part(roadCategoryValid=True, roadCategory=0),
            vehicle=part(virtualGps=False, speedKph=108., latitude=24., longitude=121.),
            route=part(remainingDistanceM=5000-i*30, totalDistanceM=10000),
            navigationStatus=part(guidanceActive=True, offRoute=False, routePresent=True))
  sm = Bus(carrotNavi=nav, carState=Obj(canValid=True, canTimeout=False, gearShifter='drive', vEgo=30.))
  sm.valid = sm.alive = dict.fromkeys(sm, True)
  sm.logMonoTime = dict.fromkeys(sm, t)
  return sm


def push(tracker, sm, enabled=True):
  nav = parse_carrot_navi_control(sm['carrotNavi'])
  return tracker.observe(sm, nav, enabled, sm.logMonoTime['carrotNavi'])
