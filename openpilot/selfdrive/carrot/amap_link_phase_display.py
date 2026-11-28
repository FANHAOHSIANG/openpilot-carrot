"""Experimental Link phase annotation only. Never use for vehicle control."""
def link_phase_payload(snapshot, now_ns):
  empty = {"experimentalPhaseRaw": -1, "experimentalPhaseDeadlineMonoTimeNanos": 0}
  def obj(v):
    return v if isinstance(v, dict) else {}
  if snapshot.get("connected") is not True or type(now_ns) is not int or now_ns <= 0:
    return empty
  items = obj(snapshot.get("items"))
  status, record = obj(items.get("navigation_status")), obj(items.get("traffic_signal"))
  st, value = obj(status.get("value")), obj(record.get("value"))
  if (status.get("present") is not True or st.get("guidance_active") is not True
      or st.get("off_route", False) is not False or record.get("present") is not True
      or value.get("source") != "amap_link" or value.get("visible") is not True):
    return empty
  phase = obj(value.get("experimental_link_phase"))
  raw, remain = phase.get("status_raw"), phase.get("remain_sec")
  if (type(phase.get("version")) is not int or phase["version"] != 1
      or phase.get("scope") != "display_preview_only" or phase.get("color_verified") is not False
      or phase.get("control_input") is not False or type(raw) is not int or raw not in (2, 4)
      or phase.get("phase_candidate") != {2: "green_candidate", 4: "red_candidate"}[raw]
      or type(remain) is not int or not 1 <= remain <= 999
      or type(obj(value.get("ui_counter")).get("remain_sec")) is not int
      or obj(value.get("ui_counter")).get("remain_sec") != remain):
    return empty
  generated, stamp, sent, received = (phase.get("generated_at_ms"), record.get("source_timestamp_ms"),
                                      record.get("sent_at_ms"), record.get("received_mono_ns"))
  if any(type(v) is not int or v <= 0 for v in (generated, stamp, sent, received)):
    return empty
  age = sent - min(generated, stamp)
  if not 0 <= age < 1000 or generated > sent or stamp > sent or abs(generated-stamp) > 1000 or now_ns < received:
    return empty
  deadline = received + (1000-age)*1_000_000
  if now_ns >= deadline:
    return empty
  return {"experimentalPhaseRaw": raw, "experimentalPhaseDeadlineMonoTimeNanos": deadline}
