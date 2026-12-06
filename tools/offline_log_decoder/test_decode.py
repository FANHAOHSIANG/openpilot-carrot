"""Wire-format regression tests with synthetic, privacy-seeded logs."""
import csv
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

import numpy as np
import zstandard

from decode import OBSERVE, SCHEMA_COMMIT, decode, event_schema

ORIGIN = 9_000_000_000_000_000
PRIVATE = "PRIVATE_FIXTURE_zoe@example.invalid"


def event(service, offset, payload, *, valid=True, first_segment_words=None):
    return event_schema().new_message(num_first_segment_words=first_segment_words,
                                      logMonoTime=ORIGIN + offset, valid=valid,
                                      **{service: payload}).to_bytes()


def fixture(with_settings=True):
    entries = [{"key": "DongleId", "value": PRIVATE.encode()}]
    if with_settings:
        entries.extend([{"key": "ModelCurveCentering", "value": b"1"},
                        {"key": "ModelCurveCenteringV15ClosedCourse", "value": b"0"},
                        {"key": "CurveCenteringV2Observe", "value": b"1"}])
    line = dict(x=[0, 10], y=[1.8, 1.9], t=[0, 1])
    model = event("modelV2", 100, dict(
        frameId=123, frameIdExtra=119, timestampEof=ORIGIN + 50, modelExecutionTime=0.015,
        position=dict(x=[0, 10], y=[0, 0.1]), laneLines=[line], roadEdges=[line],
        laneLineProbs=[0.95], laneLineStds=[0.1], roadEdgeStds=[0.15],
        rawPredictions=PRIVATE.encode(), action=dict(desiredCurvature=0.001)),
        first_segment_words=1)
    assert struct.unpack_from("<I", model)[0] > 0
    log_record = {"msg": {"event": OBSERVE, "mode": "observe_only", "version": 2,
                          "frame_id": 123, "reason": "curve", "lane_curvature": 0.001,
                          "lane_probs": [0.9, 0.95], "private": PRIVATE,
                          "source_ns": {"modelV2": ORIGIN + 100, "carState": ORIGIN + 110,
                                        "controlsState": ORIGIN + 140, "private": ORIGIN}},
                  "host": PRIVATE, "ctx": {"dongle_id": PRIVATE}}
    return [
        event("initData", -99, dict(dongleId=PRIVATE, bootlogId=PRIVATE, params=dict(entries=entries),
                                   gitCommit=SCHEMA_COMMIT if with_settings else PRIVATE)),
        event("gpsLocation", 95, dict(latitude=49.123456789, longitude=101.987654321)),
        model,
        event("carState", 110, dict(steeringAngleDeg=5.25, steeringPressed=True, logCarrot=PRIVATE,
                                   datetime=9876543210123)),
        event("lateralPlan", 120, dict(modelMonoTime=ORIGIN + 100, curvatures=[0.002])),
        event("longitudinalPlan", 130, dict(modelMonoTime=ORIGIN + 100, aTarget=float("nan"))),
        event("controlsState", 140, dict(lateralPlanMonoTime=ORIGIN + 120,
                                         longitudinalPlanMonoTime=ORIGIN + 130,
                                         modelCurveCenteringDelta=0.0001, modelCurveCenteringEnabled=True)),
        event("carControl", 150, dict(latActive=True, actuators=dict(curvature=0.002)), valid=False),
        event("logMessage", 155, json.dumps({"msg": PRIVATE})),
        event("logMessage", 160, json.dumps(log_record)),
    ]


def compress(payload):
    return zstandard.ZstdCompressor(write_checksum=True).compress(payload)


class DecoderTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def zip(self, archive, members):
        path = self.root / archive
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
            for name, data in members:
                zipped.writestr(name, data)
        return path

    def test_cli_batch_exports_alignment_and_privacy(self):
        events = fixture()
        raw = b"".join(events)
        # Cut inside an event so decoding must cross a Zstandard frame boundary.
        compressed = compress(raw[:73]) + compress(raw[73:])
        archive = self.zip(PRIVATE + ".zip", [(f"{PRIVATE}/20/rlog.zst", compressed),
                                               (f"{PRIVATE}/21/rlog.zst", compressed),
                                               ("22/qlog.zst", compressed)])
        second = self.zip("settings-missing.zip", [("rlog.zst", compress(b"".join(fixture(False))))])
        previous = archive.read_bytes()
        output = self.root / "exports"
        cli = Path(__file__).with_name("decode.py")
        command = [sys.executable, str(cli), str(archive), str(second), "-o", str(output)]
        run = subprocess.run(command, check=True, capture_output=True, text=True)
        self.assertIn("21 rows; 3 segments; 0 input errors", run.stdout)
        self.assertEqual(archive.read_bytes(), previous)
        self.assertEqual(subprocess.run(command, capture_output=True).returncode, 2)
        for path in output.iterdir():
            exported = path.read_text(encoding="utf-8")
            for private in (PRIVATE, str(ORIGIN), "49.123456789", "101.987654321", "9876543210123"):
                self.assertNotIn(private, exported)
        rows = [json.loads(line) for line in (output / "events.jsonl").read_text().splitlines()]
        report = json.loads((output / "report.json").read_text())
        with (output / "events.csv").open(newline="", encoding="utf-8") as csv_file:
            csv_rows = list(csv.DictReader(csv_file))
        self.assertEqual(len(csv_rows), len(rows))
        self.assertEqual(json.loads(csv_rows[0]["laneLines"])[0]["x"], [0.0, 10.0])
        self.assertEqual(csv_rows[0]["frameId"], "123")
        model, car, lat, long, control, command, observe = rows[:7]
        self.assertEqual(model["relative_ns"], 0)
        self.assertEqual(model["data"]["timestampEof_relative_ns"], -50)
        self.assertEqual(model["data"]["roadEdges"][0]["x"], [0.0, 10.0])
        self.assertEqual(model["data"]["frameIdExtra"], 119)
        np.testing.assert_allclose(model["data"]["modelExecutionTime"], 0.015)
        np.testing.assert_allclose(control["data"]["modelCurveCenteringDelta"], 0.0001)
        self.assertTrue(control["data"]["modelCurveCenteringEnabled"])
        self.assertTrue(car["data"]["steeringPressed"])
        self.assertEqual(car["data"]["steeringAngleDeg"], 5.25)
        self.assertEqual(lat["data"]["modelMonoTime_relative_ns"], model["relative_ns"])
        self.assertEqual(long["data"]["modelMonoTime_relative_ns"], model["relative_ns"])
        self.assertIsNone(long["data"]["aTarget"])
        self.assertEqual(control["data"]["lateralPlanMonoTime_relative_ns"], lat["relative_ns"])
        self.assertEqual(control["data"]["longitudinalPlanMonoTime_relative_ns"], long["relative_ns"])
        self.assertFalse(command["valid"])
        self.assertEqual(observe["service"], OBSERVE)
        self.assertEqual(observe["data"]["source_relative_ns"], {"modelV2": 0, "carState": 10,
                                                                  "controlsState": 40})
        self.assertEqual(observe["data"]["frame_id"], model["data"]["frameId"])
        self.assertEqual(rows[7]["segment_id"], 2)
        self.assertEqual(rows[14]["archive_id"], 2)
        self.assertEqual(model["params_snapshot"], {"ModelCurveCentering": True,
                                                    "ModelCurveCenteringV15ClosedCourse": False,
                                                    "CurveCenteringV2Observe": True})
        self.assertTrue(all(value is None for value in rows[14]["params_snapshot"].values()))
        self.assertEqual(report["segments"][0]["valid_true_samples"]["steeringPressed"], 1)
        self.assertEqual(report["segments"][0]["valid_events"]["carControl"], 0)
        self.assertEqual(report["segments"][0]["build_commit"], "matches")
        self.assertEqual(report["segments"][2]["build_commit"], "differs")
        self.assertEqual(set(report["events"].values()), {3})

    def test_corrupt_members_do_not_publish_partial_rows(self):
        complete_message = fixture()[2]
        truncated_frame = compress(complete_message)[:-1]
        truncated_message = compress(complete_message + complete_message[:12])
        archive = self.zip("partial.zip", [("frame/rlog.zst", truncated_frame),
                                           ("message/rlog.zst", truncated_message),
                                           ("good/rlog.zst", compress(complete_message))])
        empty = self.zip("empty.zip", [("qlog.zst", truncated_frame)])
        output = self.root / "exports"
        report = decode([archive, empty], output)
        self.assertEqual(report["events"]["modelV2"], 1)
        self.assertEqual([segment["segment_id"] for segment in report["segments"]], [3])
        self.assertEqual([error["error"] for error in report["errors"]],
                         ["ValueError", "ValueError", "no_rlog_members"])
        self.assertEqual(len((output / "events.jsonl").read_text().splitlines()), 1)

    def test_stream_reads_multiple_compressed_chunks(self):
        # Random payload compresses to more than the stream's input buffer.
        raw = np.random.default_rng(42).bytes(200_000)
        frames = event("modelV2", 0, dict(frameId=1, rawPredictions=raw))
        frames += event("modelV2", 1, dict(frameId=2))
        archive = self.zip("stream.zip", [("rlog.zst", compress(frames))])
        report = decode([archive], self.root / "exports")
        self.assertEqual(report["events"]["modelV2"], 2)
        self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()
