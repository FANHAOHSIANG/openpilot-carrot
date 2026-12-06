"""Decode CarrotPilot rlogs using the bundled, pinned Cereal schema."""
import argparse
from collections import Counter
import csv
from functools import lru_cache
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import tempfile
import zipfile

import capnp
import zstandard

SCHEMA = Path(__file__).resolve().parent / "schema"
MODEL = "modelV2"
OBSERVE = "curveCenteringV2Observe"
PARAMS = ("ModelCurveCentering", "CurveCenteringV2Observe", "ModelCurveCenteringV15ClosedCourse")
XYZT = ("x", "y", "z", "t", "xStd", "yStd", "zStd")
FIELDS = {
    MODEL: ("frameId", "frameIdExtra", "frameAge", "frameDropPerc", "modelExecutionTime",
            "laneLineProbs", "laneLineStds", "roadEdgeStds", "action.desiredCurvature",
            "action.desiredAcceleration", "action.shouldStop"),
    "carState": ("vEgo", "aEgo", "yawRate", "steeringAngleDeg", "steeringRateDeg",
                 "steeringTorque", "steeringPressed", "brakePressed", "gasPressed",
                 "canValid", "steeringCurvature"),
    "controlsState": ("curvature", "desiredCurvature", "modelCurveCenteringEnabled",
                      "modelCurveCenteringDelta", "activeLaneLine"),
    "carControl": ("enabled", "latActive", "longActive", "currentCurvature",
                   "actuators.curvature", "actuators.steeringAngleDeg", "actuators.torque",
                   "actuators.accel"),
    "lateralPlan": ("laneWidth", "dPathPoints", "mpcSolutionValid", "useLaneLines",
                    "psis", "curvatures", "curvatureRates", "solverExecutionTime", "distances"),
    "longitudinalPlan": ("accels", "speeds", "jerks", "aTarget", "shouldStop",
                         "allowThrottle", "allowBrake", "processingDelay", "solverExecutionTime",
                         "plannerExecutionTime"),
}
REFERENCES = {
    MODEL: ("timestampEof",),
    "controlsState": ("longitudinalPlanMonoTime", "lateralPlanMonoTime"),
    "lateralPlan": ("modelMonoTime",),
    "longitudinalPlan": ("modelMonoTime",),
}
OBSERVE_NUMBERS = ("version", "frame_id", "direction", "speed_mps", "raw_curvature",
                   "lane_curvature", "model_inward_bias_m", "ego_midpoint_offset_m",
                   "recorded_v1_delta")
OBSERVE_BOOLS = ("v1_enabled", "large_radius_candidate", "raw_outside_v1_range")
REASONS = ("lane_confidence", "geometry_missing", "lane_geometry", "lane_slope", "nonfinite",
           "curve", "straight_or_uncertain", "invalid_geometry")
METRICS = {
    MODEL: ("modelExecutionTime", "action.desiredCurvature"),
    "controlsState": ("modelCurveCenteringDelta", "curvature", "desiredCurvature"),
    "carState": ("steeringAngleDeg",),
    OBSERVE: ("lane_curvature", "model_inward_bias_m"),
}
META = ("archive_id", "segment_id", "event_index", "relative_ns", "service", "valid")


@lru_cache
def event_schema():
    for line in (SCHEMA / "SHA256SUMS").read_text(encoding="ascii").splitlines():
        digest, name = line.split("  ", 1)
        if hashlib.sha256((SCHEMA / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Bundled schema checksum mismatch: {name}")
    return capnp.load(str(SCHEMA / "log.capnp"), imports=[str(SCHEMA)]).Event


class ZstdStream(io.RawIOBase):
    """Stream concatenated frames and reject incomplete final frames."""

    def __init__(self, source):
        super().__init__()
        self.source = source
        self.frame = None
        self.pending = memoryview(b"")
        self.seen_frame = False

    def readable(self):
        return True

    def readinto(self, buffer):
        while not self.pending:
            chunk = self.source.read(16 * 1024)
            if not chunk:
                if self.frame is not None or not self.seen_frame:
                    raise ValueError("Missing or truncated Zstandard frame")
                return 0
            while chunk:
                if self.frame is None:
                    self.frame = zstandard.ZstdDecompressor(max_window_size=128 * 1024 * 1024).decompressobj()
                decoded = self.frame.decompress(chunk)
                self.pending = memoryview(bytes(self.pending) + decoded)
                chunk = self.frame.unused_data
                if self.frame.eof:
                    self.frame = None
                    self.seen_frame = True
        size = min(len(buffer), len(self.pending))
        buffer[:size] = self.pending[:size]
        self.pending = self.pending[size:]
        return size


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Truncated Cap’n Proto event")
    return data


def messages(stream):
    """Read unpacked Cap’n Proto framing without using native file descriptors."""
    while header := stream.read(8):
        if len(header) != 8:
            raise ValueError("Truncated Cap’n Proto header")
        segments = struct.unpack_from("<I", header)[0] + 1
        if segments > 512:
            raise ValueError("Too many Cap’n Proto segments")
        table = header + read_exact(stream, (segments // 2) * 8)
        size = 8 * sum(struct.unpack_from(f"<{segments}I", table, 4))
        if size > 64 * 1024 * 1024:
            raise ValueError("Cap’n Proto event exceeds 64 MiB")
        yield table + read_exact(stream, size)


def numeric(value):
    if type(value) in (bool, int):
        return value
    if type(value) is float:
        return value if math.isfinite(value) else None
    if isinstance(value, (list, capnp.lib.capnp._DynamicListReader)):
        return [numeric(item) for item in value]
    return None


def project(payload, fields):
    result = {}
    for field in fields:
        value = payload
        for part in field.split("."):
            value = getattr(value, part)
        result[field] = numeric(value)
    return result


def observation(raw):
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(record, dict):
        return None
    # SwagFormatter wraps cloudlog.event fields in the "msg" object.
    record = record.get("msg", record)
    if not isinstance(record, dict) or record.get("event") != OBSERVE:
        return None
    result = {key: numeric(record[key]) for key in OBSERVE_NUMBERS
              if type(record.get(key)) in (int, float) and -1e100 < record[key] < 1e100}
    result.update({key: record[key] for key in OBSERVE_BOOLS if type(record.get(key)) is bool})
    if record.get("reason") in REASONS:
        result["reason"] = record["reason"]
    if record.get("mode") == "observe_only":
        result["mode"] = "observe_only"
    probs = record.get("lane_probs")
    if isinstance(probs, list) and len(probs) == 2:
        result["lane_probs"] = [numeric(item) if type(item) in (float, int) else None for item in probs]
    return result, record.get("source_ns")


def relative_stamp(stamp, origin):
    return stamp - origin if type(stamp) is int and 0 < stamp < 2**64 else None


class Summary:
    def __init__(self):
        self.counts = Counter()
        self.valid_counts = Counter()
        self.booleans = Counter()
        self.metrics = {}
        self.relative_ns = None

    def add(self, row):
        service = row["service"]
        self.counts[service] += 1
        if not row["valid"]:
            return
        self.valid_counts[service] += 1
        stamp = row["relative_ns"]
        low, high = self.relative_ns or (stamp, stamp)
        self.relative_ns = [min(low, stamp), max(high, stamp)]
        data = row["data"]
        for field in ("steeringPressed", "gasPressed", "brakePressed", "modelCurveCenteringEnabled"):
            if data.get(field) is True:
                self.booleans[field] += 1
        for field in METRICS.get(service, ()):
            value = data.get(field)
            if value is None:
                continue
            stats = self.metrics.setdefault(f"{service}.{field}", [0, 0.0, value, value])
            stats[0] += 1
            stats[1] += (value - stats[1]) / stats[0]
            stats[2] = min(stats[2], value)
            stats[3] = max(stats[3], value)

    def report(self):
        return {
            "events": {key: self.counts[key] for key in (*FIELDS, OBSERVE)},
            "valid_events": {key: self.valid_counts[key] for key in (*FIELDS, OBSERVE)},
            "valid_true_samples": {key: self.booleans[key] for key in (
                "steeringPressed", "gasPressed", "brakePressed", "modelCurveCenteringEnabled")},
            "valid_relative_ns_range": self.relative_ns,
            "valid_numeric_stats": {key: dict(zip(("count", "mean", "min", "max"), values))
                                    for key, values in self.metrics.items()},
        }


def decode_member(stream, archive_id, segment_id, emit):
    origin = None
    toggles = dict.fromkeys(PARAMS)
    summary = Summary()
    init_count = 0
    build_status = "unknown"
    for index, blob in enumerate(messages(stream)):
        with event_schema().from_bytes(blob) as event:
            try:
                service = event.which()
            except capnp.KjException:
                # Newer builds may have additional union arms.
                summary.counts["unknown_union"] += 1
                continue
            if service == "initData":
                init_count += 1
                init = event.initData
                commit = init.gitSrcCommit or init.gitCommit
                if commit:
                    build_status = ("matches" if commit == SCHEMA_COMMIT else "differs")
                toggles = dict.fromkeys(PARAMS)
                for entry in init.params.entries:
                    key = entry.key
                    if key in toggles:
                        toggles[key] = {b"0": False, b"1": True}.get(entry.value)
                continue
            if service == "logMessage":
                parsed = observation(event.logMessage)
                if parsed is None:
                    continue
                service = OBSERVE
                data, sources = parsed
            elif service in FIELDS:
                payload = getattr(event, service)
                data = project(payload, FIELDS[service])
                if service == MODEL:
                    data.update(position=project(payload.position, XYZT),
                                laneLines=[project(line, XYZT) for line in payload.laneLines],
                                roadEdges=[project(edge, XYZT) for edge in payload.roadEdges])
            else:
                continue
            stamp = event.logMonoTime
            if origin is None:
                origin = stamp
            if service == OBSERVE:
                if isinstance(sources, dict):
                    data["source_relative_ns"] = {
                        key: relative_stamp(sources.get(key), origin)
                        for key in (MODEL, "carState", "controlsState")
                    }
            else:
                for key in REFERENCES.get(service, ()):
                    data[key + "_relative_ns"] = relative_stamp(getattr(payload, key), origin)
            row = dict(archive_id=archive_id, segment_id=segment_id, event_index=index,
                       relative_ns=stamp - origin, service=service, valid=bool(event.valid),
                       params_snapshot=toggles, data=data)
            summary.add(row)
            emit(row)
    report = summary.report()
    report.update(archive_id=archive_id, segment_id=segment_id, init_data_count=init_count,
                  build_commit=build_status, params_snapshot=toggles,
                  unknown_union_events=summary.counts["unknown_union"])
    return report


def compact_json(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def decode(inputs, output):
    event_schema()
    output.mkdir(parents=True, exist_ok=False)
    segments = []
    errors = []
    data_fields = sorted({field for fields in FIELDS.values() for field in fields} |
                         {key + "_relative_ns" for keys in REFERENCES.values() for key in keys} |
                         set(OBSERVE_NUMBERS + OBSERVE_BOOLS) |
                         {"position", "laneLines", "roadEdges", "source_relative_ns",
                          "reason", "mode", "lane_probs"})
    with (output / "events.csv").open("w", newline="", encoding="utf-8") as csv_file, \
         (output / "events.jsonl").open("w", encoding="utf-8") as jsonl:
        writer = csv.DictWriter(csv_file, fieldnames=[*META, *PARAMS, *data_fields])
        writer.writeheader()
        for archive_id, archive in enumerate(inputs, 1):
            try:
                zipped = zipfile.ZipFile(archive)
            except (OSError, zipfile.BadZipFile) as error:
                errors.append(dict(archive_id=archive_id, error=type(error).__name__))
                continue
            with zipped:
                members = [info for info in zipped.infolist() if not info.is_dir() and
                           info.filename.replace("\\", "/").split("/")[-1] == "rlog.zst"]
                if not members:
                    errors.append({"archive_id": archive_id, "error": "no_rlog_members"})
                for segment_id, member in enumerate(members, 1):
                    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as staged:
                        try:
                            with zipped.open(member) as compressed, \
                                 io.BufferedReader(ZstdStream(compressed)) as stream:
                                report = decode_member(stream, archive_id, segment_id,
                                                       lambda row: staged.write(compact_json(row) + "\n"))
                        except (ValueError, RuntimeError, EOFError, zipfile.BadZipFile,
                                NotImplementedError, capnp.KjException, zstandard.ZstdError) as error:
                            errors.append(dict(archive_id=archive_id, segment_id=segment_id,
                                               error=type(error).__name__))
                            continue
                        staged.seek(0)
                        for line in staged:
                            row = json.loads(line)
                            flat = {key: row[key] for key in META}
                            flat.update(row["params_snapshot"])
                            flat.update({key: compact_json(value) if isinstance(value, (list, dict))
                                         else value for key, value in row["data"].items()})
                            writer.writerow(flat)
                            jsonl.write(line)
                        segments.append(report)
    counts = {key: sum(segment["events"][key] for segment in segments) for key in (*FIELDS, OBSERVE)}
    report = dict(schema_commit=SCHEMA_COMMIT, archives=len(inputs), events=counts,
                  segments=segments, errors=errors)
    (output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n",
                                        encoding="utf-8")
    return report


SCHEMA_COMMIT = "665a0d6e3ee26c92e7939bc136e2d048a35189e7"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", nargs="+", type=Path, help="ZIP files in the desired archive order")
    parser.add_argument("-o", "--output", required=True, type=Path, help="New output directory")
    args = parser.parse_args()
    try:
        report = decode(args.zip, args.output)
    except (OSError, ValueError, capnp.KjException) as error:
        parser.exit(2, f"Setup or output failed ({type(error).__name__}).\n")
    count = sum(report["events"].values())
    print(f"{count} rows; {len(report['segments'])} segments; {len(report['errors'])} input errors")
    return int(bool(report["errors"]) or count == 0)


if __name__ == "__main__":
    raise SystemExit(main())
