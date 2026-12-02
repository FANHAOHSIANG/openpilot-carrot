"""Passive ADAS evidence. Never transmit CAN, query ECUs or change Params."""
from collections import Counter

WATCH = (0x50, 0x110, 0x12A, 0x160, 0x165, 0x16A, 0x1A0, 0x730, 0x738)

def firmware_report(cp):
  rows = []
  for fw in cp.carFw:
    version = bytes(fw.fwVersion)
    rows.append(dict(ecu=str(fw.ecu), address=int(fw.address), bus=int(fw.bus),
                     response_address=int(fw.responseAddress), firmware_hex=version.hex(),
                     firmware_text=''.join(chr(v) if 32 <= v < 127 else '.' for v in version)))
  found = any(r["ecu"] == "adas" and r["address"] == 0x730 and r["firmware_hex"] for r in rows)
  hyundai = str(cp.brand).lower() == "hyundai"
  return dict(vehicle=str(cp.carFingerprint), brand=str(cp.brand),
              verdict="firmware_recorded" if found and hyundai else "unknown",
              firmware=rows)

def log_report(events):
  counts = Counter()
  fw_reports = []
  event_counts = Counter()
  for event in events:
    kind = event.which()
    if kind == "carParams":
      report = firmware_report(event.carParams)
      if report not in fw_reports:
        fw_reports.append(report)
    elif kind in ("can", "sendcan"):
      event_counts[kind] += 1
      for frame in getattr(event, kind):
        addr = int(frame.address)
        if addr in WATCH:
          counts[kind, int(frame.src), addr] += 1
  return dict(firmware_reports=fw_reports, event_counts=dict(event_counts),
              frames=[dict(stream=kind, src=src, address=addr, count=n,
                           source_kind="tx_requested" if kind == "sendcan" else
                           ("rx_candidate" if 0 <= src < 128 else "flagged_or_echo"))
                      for (kind, src, addr), n in sorted(counts.items())],
              note="CAN addresses alone cannot prove ECU identity or absence. Raw src is retained; rx_candidate is not authenticated OEM origin.")
