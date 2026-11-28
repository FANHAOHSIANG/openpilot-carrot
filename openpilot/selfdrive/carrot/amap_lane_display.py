"""Bounded AMap recommendation candidates for observation only, never control."""
import json
from .amap_exit_display import _deadline

TTL_NS = 2_000_000_000
EMPTY = {"valid": False, "deadlineMonoTimeNanos": 0, "fieldsJson": ""}

def _dict(v):
  return v if type(v) is dict else {}

def _int(v, limit):
  return type(v) is int and 0 <= v <= limit

def lane_display_payload(snapshot, now):
  if snapshot.get("connected") is not True:
    return dict(EMPTY)
  items = _dict(snapshot.get("items"))
  guide, status = _dict(items.get("guidance_current")), _dict(items.get("navigation_status"))
  sv = _dict(status.get("value"))
  independent = "amap_lane_candidate" in sv
  if sv.get("off_route", False) is not False:
    return dict(EMPTY)
  if independent:
    if status.get("present") is not True or sv.get("mode") != "guiding" or sv.get("route_present") is not True:
      return dict(EMPTY)
    info = _dict(sv.get("amap_lane_candidate"))
    ctx = _dict(info.get("road_context"))
    if info.get("carrier") != "navigation_status" or ctx.get("same_source_geometry") is not True:
      return dict(EMPTY)
    if not _int(ctx.get("route_id"),4294967295) or not all(_int(ctx.get(k),50000) for k in ("segment_index","link_index","point_index")):
      return dict(EMPTY)
    carrier = status
  else:
    if guide.get("present") is not True or sv.get("guidance_active") is not True:
      return dict(EMPTY)
    info = _dict(_dict(guide.get("value")).get("amap_lane_candidate"))
    carrier = guide
  if type(info.get("version")) is not int or info["version"] != 1 or info.get("scope") != "display_only":
    return dict(EMPTY)
  generated, stamp = info.get("generated_at_ms"), carrier.get("source_timestamp_ms")
  if any(type(x) is not int or x <= 0 for x in (generated, stamp)) or abs(generated-stamp) > 1000:
    return dict(EMPTY)
  if independent and generated != stamp:
    return dict(EMPTY)
  deadline = min(_deadline(carrier, generated, now), _deadline(carrier, stamp, now),
                 _deadline(status, status.get("source_timestamp_ms"), now))
  if not 0 < deadline-now <= TTL_NS:
    return dict(EMPTY)
  c = _dict(info.get("candidate"))
  source, n, rows = c.get("source"), c.get("count"), c.get("lanes")
  if source not in ("amap_auto_13012", "amap_link_14") or c.get("control_input") is not False or c.get("absolute_mapping_verified") is not False or c.get("absolute_lane_index") is not None:
    return dict(EMPTY)
  if independent and source != "amap_link_14":
    return dict(EMPTY)
  if not _int(n,32) or n < 1 or type(rows) is not list or len(rows) != n:
    return dict(EMPTY)
  out=[]
  for i,r in enumerate(rows):
    r = _dict(r)
    index, back, front, advice = (r.get(k) for k in ("index","back_code","front_code","advised"))
    if type(index) is not int or index != i or not _int(back,65535 if source=="amap_auto_13012" else 255):
      return dict(EMPTY)
    if "advised" not in r or (advice is not None and type(advice) is not bool):
      return dict(EMPTY)
    if source=="amap_auto_13012":
      if front is not None:
        return dict(EMPTY)
    elif not _int(front,255) or advice is not (front != 255):
      return dict(EMPTY)
    out.append({"index":i,"back_code":back,"front_code":front,"advised":advice})
  # Optional Link extension; all-or-nothing. Unknown or contradictory metadata
  # never overrides the existing guidance, and never implies a physical lane.
  if source == "amap_link_14":
    codes = [r.get("optimal_code") for r in rows]
    if all(_int(v,255) and (v == 255 or out[i]["advised"] is True) for i,v in enumerate(codes)):
      for i,v in enumerate(codes):
        out[i]["optimal_code"] = v
  age=info.get("observation_age_ms")
  observed=info.get("observed_at_ms")
  if age is not None or observed is not None:
    max_age=180000 if source=="amap_auto_13012" else 2000
    if not _int(age,max_age-1) or type(observed) is not int or observed<=0:
      return dict(EMPTY)
    if not -1000 <= generated-observed < max_age or abs((generated-observed)-age)>2500:
      return dict(EMPTY)
    deadline=min(deadline, now+(max_age-age)*1000000)
  if independent:
    # Anchor to the original observation and receipt, not each publish heartbeat.
    if not _int(age,1999) or type(observed) is not int or not 0 < observed <= generated:
      return dict(EMPTY)
    deadline=min(deadline,_deadline(status,observed,now),status["received_mono_ns"]+(2000-age)*1000000)
    if deadline <= now:
      return dict(EMPTY)
  fields={"source":source,"count":n,"lanes":out,"absolute_mapping_verified":False,"control_input":False}
  if independent:
    fields.update(carrier="navigation_status",road_context={k:ctx[k] for k in ("route_id","segment_index","link_index","point_index","same_source_geometry")})
  if age is not None:
    fields["observation_age_ms"]=age
  return {"valid":True,"deadlineMonoTimeNanos":deadline,"fieldsJson":json.dumps(fields,separators=(",",":"))}

def candidate_count(raw):
  """Only neutral aggregate counts for display, not physical lane positions."""
  if type(raw) is not str or not 0 < len(raw) <= 8192:
    return None
  try:
    c=json.loads(raw)
    if type(c) is not dict or c.get("source") not in ("amap_auto_13012","amap_link_14") or c.get("control_input") is not False or c.get("absolute_mapping_verified") is not False:
      return None
    n,rows=c.get("count"),c.get("lanes")
    if not _int(n,32) or n<1 or type(rows) is not list or len(rows)!=n:
      return None
    if any(type(r) is not dict or type(r.get("index")) is not int or r["index"]!=i or "advised" not in r or (r["advised"] is not None and type(r["advised"]) is not bool) for i,r in enumerate(rows)):
      return None
    return (sum(r["advised"] is True for r in rows),n,sum(r["advised"] is None for r in rows))
  except (ValueError,TypeError,RecursionError):
    return None
