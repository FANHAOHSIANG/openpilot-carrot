"""Offline comparison of session/event rejection scopes. No actuator output.
Requires independently verified route event identifiers. Never infer identity
from speed, turn text, distance or time. Unverified rows remain inconclusive.
"""
from collections import Counter
import argparse
import json
import math

def review(rows):
    rejected_sessions, rejected_events = set(), set()
    counts = Counter()
    for row in rows:
        session = row.get("session")
        if not isinstance(session, str) or not session:
            counts["missing_session"] += 1
            continue
        event = row.get("event_id")
        route = row.get("route_id")
        revision = row.get("route_revision")
        verified = (row.get("identity_verified") is True and
                    isinstance(event, str) and bool(event) and
                    isinstance(route, str) and bool(route) and
                    type(revision) is int and revision >= 0)
        key = (session, route, revision, event) if verified else None
        if row.get("active") is not True or row.get("off_route") is not False:
            counts["inactive_or_offroute"] += 1
            continue
        if row.get("fresh") is not True:
            counts["withdrawn_or_stale"] += 1
            continue
        ego, target = row.get("ego_kph"), row.get("target_kph")
        if not all(type(v) in (int, float) and math.isfinite(v) for v in (ego, target)) or ego <= 0 or not 10 <= target <= 200:
            counts["missing_speed"] += 1
            continue
        over = abs(target-ego) > .20*ego + 1e-9
        if over:
            rejected_sessions.add(session)
            if key is not None:
                rejected_events.add(key)
        if not verified:
            counts["unverified_event"] += 1
            continue
        if key in rejected_events:
            counts["event_rejected"] += 1
        elif session in rejected_sessions:
            counts["different_verified_event_after_session_rejection"] += 1
        else:
            counts["neither_scope_rejected"] += 1
    return {"counts": dict(counts), "control_usable": False,
            "note": "Comparison only: no eligibility, selected-exit distance or speed command is produced."}

def self_test():
    base = dict(session="s",route_id="r",route_revision=1,event_id="a",identity_verified=True,active=True,off_route=False,fresh=True,ego_kph=100,target_kph=90)
    rows = [base | {"target_kph":50}, base, base | {"event_id":"b"},
            base | {"event_id":"b","fresh":False}, base | {"event_id":"b","identity_verified":False},
            base | {"event_id":"b","off_route":True}, base | {"session":"s2"}]
    expected = {"event_rejected":2,"different_verified_event_after_session_rejection":1,
                "withdrawn_or_stale":1,"unverified_event":1,"inactive_or_offroute":1,"neither_scope_rejected":1}
    assert review(rows)["counts"] == expected
    assert review([base | {"target_kph":80}])["counts"] == {"neither_scope_rejected":1}
    assert review([base | {"target_kph":80.0-0.01}])["counts"] == {"event_rejected":1}
    print("3 offline scope scenarios passed")

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("jsonl",nargs="?")
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test:
        self_test()
    elif a.jsonl:
        with open(a.jsonl,encoding="utf-8") as f:
            print(json.dumps(review(json.loads(line) for line in f if line.strip()),indent=2))
    else:
        p.error("provide JSONL or --self-test")
