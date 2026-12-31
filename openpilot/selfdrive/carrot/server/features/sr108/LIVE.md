# SR109 live navigation check on C4

## Paired SR offline input on C4

Use Carrot Web → 導航連動 · NAVI／vNAVI → 外部 NAVI（高德）與共用設定 → SR 離線導航 · PRE／NOO.
Change settings while parked and offroad, then restart C4. These are experimental
features for closed-course testing.

* `SROfflineExitPre` defaults to on for an unset parameter. An existing zero
  stays off. This can reduce the actual cruise speed cap within 800 m of a
  verified, selected exit. Pairing, navigation speed control, active longitudinal
  control and the existing PRE checks still apply. The default speed gap is 20%.
* `SROfflineNoo` is an independent opt-in for JetLink N16 Nav. It does not select
  the model or enable longitudinal control. It can change the model's trajectory.
  The paired worker checks C4 GPS against the active Valhalla route and checks
  the current maneuver twice. Three distinct consistent progress and GPS pairs
  for the same step are required before delivery. A complete map and supported
  direction must be available together. The standalone command below cannot
  authorize delivery.
* Modeld reads a private tmpfs snapshot only for the pinned N16 model. The
  image and instruction expire together after at most 500 ms. Stock and external
  navigation take priority. Cancellation, a different step, a route change or
  invalid progress withdraws the snapshot. The internal fallback and all other
  models keep their existing inputs. This path does not issue steering,
  turn-signal or lane-change commands or load the separate NOO v8 models.
* `sr_noo` in `/dev/shm/carrot-jetlink-model.json` reports receiver status.
  `paired` indicates a valid snapshot at sampling time. It makes no claim
  about maneuver execution. Offline tests cannot establish on-road behavior.

## Standalone route check

The standalone `--live` process reads the active Bridge route and raw GPS on C4. It parses the same Navi V2 guidance as Carrot, independently matches C4 to the full Valhalla path and compares progress and turn identity before reporting the K and N16 input check. No controller or model receives these test inputs. It never publishes, selects a model, enables NOO, writes a route file or starts at boot.

With this checkout and its web server running, install Taiwan offline data in Bridge SR109. While parked with a GPS fix, start a Valhalla route in Bridge and run from the checkout root

```sh
bash openpilot/selfdrive/carrot/server/features/sr108/run_noo.sh --live
```

Stop with Ctrl+C. No Mac or AMap key is needed. A live GPS fix, active carrotMan and the local SR service on port 7000 are required. Some parked C4 configurations suspend positioning. Output is a momentary observation at up to 2 Hz, not a driving signal.

- `paired` means map and instruction inputs were constructed. A null n16_command means no command is encoded for this frame. No vehicle actuation or on-device inference was tested.
- `command_only` indicates missing valid map imagery.
- `external_navigation` means a different source such as Gaode is present. The observer withdraws its results.
- `waiting_carrot`, `waiting_gps`, `gps_quality`, `off_route`, `progress_mismatch`, `heading_mismatch`, `turn_mismatch`, `unsupported_turn` or `changed` suppress the frame.
- `expired` means the progress lease expired. Resume with a fresh navigation session if needed.

The local token caches geometry across ticks. It does not authenticate the Android sender. GPS comparisons cannot distinguish all parallel roads, stacked roads or spoofed destinations. Timing and distance thresholds are diagnostic only. Replays and synthetic inference cannot validate vehicle behavior.

## SR116 speed source and offline estimates

The instrument feed reads the winning speed source from a valid, recent carrotMan message. It can still report this source while external navigation suspends offline evaluation. Selection describes the speed planner's output, not a brake command. A missing source must stay unknown.

Only the read-only curve comparison subdivides a run of gentle same-direction bends. Turn vertices, sparse edges, gaps, sign reversals and endpoints are preserved. The original path, matching and guidance are unchanged. For a mapped exit with verified road classes and limits, pre is the ramp limit. When ATC parameters permit, preApproach is an estimate using the ATC approach law capped by the mainline limit. Neither field indicates selection of PRE or identifies the exit the driver will actually take.

## SR116 ramp PRE comparison

The stock ATC map-fork calculation, curvature table and distance law live in
`ramp_speed.py`. The isolated SR comparison applies its own gap check to the preview.
The live exit schedule below requires independent evidence from active guidance.
The observer never writes an instruction, route or speed into messaging, Params,
CAN or cruise control. No external session is presented as stock navigation.

* With an offline route, match a fresh forward fix and the active maneuver. Use
  the selected motorway/trunk exit edge's posted limit and curve apexes along
  that ramp. A nearby link, an on-ramp, a fork or a through maneuver is insufficient.
* With Amap, prefer a verified lower native advisory. An explicit current maneuver
  vetoes a conflicting next exit. When the current maneuver is absent, require
  repeated closing distances and the named exit. Verify direction, mainline and
  local ramp geometry before comparing. A withdrawn or expired advisory cannot
  authorize a new speed. Candidate review without a policy grants no control.
* `preKph` is a guarded comparison before competition with other sources.
  `cap` is the underlying profile. `selected` comes from the recorded/live
  CarrotMan winner. A missing comparison and an inactive matched comparison
  have different meanings. Do not count GPS dropouts as through-traffic tests.

For regression, replay the recorded navigation stream separately from local
routes recalculated between measured fixes. Compare timestamps at the ramp nose
and the later named fork independently. Confirm that the trajectory stays on
the mainline beyond a mapped split before scoring a negative case. Exclude
unsynchronized samples. Fixed-input replay cannot establish actual deceleration.

### Per-exit protection in the SR review

Carrot Web exposes **SR116 高速匝道 PRE（高德／離線試算）** under
**導航連動 · NAVI／vNAVI → 外部 NAVI（高德）與共用設定**. Both observers
read the new parameters on a five-second refresh while active.

* `SR116RampLead` defaults to 2 seconds. Zero keeps the old approach curve.
  At 1 to 3, round the crossing of the map profile and measured speed with a
  quadratic transition. Its speed width is capped at 75% of the available
  difference to the fork. This does not guarantee a fixed lead in seconds.
* `SR116RampSpeed` defaults to 0 (map and curvature), with an optional lower
  ceiling in steps of 10 km/h up to 120. The ceiling cannot supply a missing
  posted limit. A qualifying native advisory is still evaluated on its own.
  These parameters never change stock ATC. The existing stock curve factor and
  curve end time are also read by the preview and still affect stock navigation.

The configured gap guard checks the more restrictive of the unrounded and displayed map
speeds. An excessive gap suppresses the current exit. Speed recovery, a changed
label, GPS loss or a timeout cannot release it. Without trustworthy location
context, the session latch remains. The review considers a subsequent
exit in the same session with consistent route identity and map source,
more than 50 m of route progress beyond the original nose, at least 300 m
between noses along the route, at least 150 m geographic separation and three
distinct advancing fixes. Recheck the new speed against the same configured gap guard.
A repeated fix cannot count twice. These are review heuristics, not calibrated
control thresholds. The review cannot authorize a live retry.

For before/after comparisons use the same recording and fixes, and the first
accepted candidate at least 1 km/h below recorded ego speed. Report the first
gap rejection separately. A recorded speed reduction does not demonstrate
that a replay candidate would have caused the vehicle to brake.

### PRE diagnostics in the paired SR trip log

C4 adds the optional `carrotMan.preDiag` record after arbitration. Only the paired
instruments channel can forward it to SR. SR samples the record, so a missing
event cannot rule out a brief selection. A value of `pre` in `selected` identifies
the published winner. Check `longActive` and measured speed separately.
`enabled` is the SR offline switch. `source` identifies the navigation path,
and `reason` is the decision on that path. `capKph` is the PRE cap before
competition. `desiredKph` is the winning output. Missing values are unknown.

The configurable gap guard uses the absolute difference between the current proposal
and measured vehicle speed, divided by measured speed. The SR ramp sign
(`targetKph`) may differ from the instantaneous `proposalKph`. Compare the
unrounded values. The service reads `PreSpeedGapPercent` once at startup for both
sources. An unset key means 20%, an invalid value selects 10%. Park and
go offroad to save a whole percentage from 10 through 20. Restart C4 to
apply it. The active threshold is `limitBp` (2000 for 20%). An exact match
passes the gap check. A larger gap withdraws PRE immediately. The live
schedule can retry only for the confirmed off-ramp on the active route. It
needs three consecutive new in-limit proposals for that exit. AMap needs
advancing guidance and native speed evidence. SR needs advancing plan progress
and an independent C4 fix. Duplicates cannot vote. An invalid approach,
withdrawn policy, source switch or further violation cancels pending votes.
Another confirmed exit starts independently. Resuming starts at current speed.

The SR129 reason `session_latched` now means that the current exit is waiting.
During `gap_over_limit` and `session_latched`, `count` reports qualifying
retry samples (0 to 2) and `latchedGapBp` preserves the first rejection.
Otherwise `count` reports approach confirmation as before. Older C4 builds
used connection or route blocks and always reported approach confirmation.
Values in basis points are rounded for diagnostics only.
`lateralDm` uses the C4 projection in decimetres. `routeM` is an unverified
distance along the selected plan. Only `distanceM` reflects the validated approach.
No coordinates, road names, route IDs, keys or free-form text are added.
