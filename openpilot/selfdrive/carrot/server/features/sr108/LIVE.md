# SR109 live navigation check on C4

This opt-in process reads the active Bridge route and raw GPS on C4. It parses the same Navi V2 guidance as Carrot, independently matches C4 to the full Valhalla path and compares progress and turn identity before reporting the K and N16 input check. No controller or model receives these test inputs. It never publishes, selects a model, enables NOO, writes a route file or starts at boot.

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
`ramp_speed.py`. The PRE selector applies the existing 20% gap check and session
latch after choosing a source. CarrotServ supplies its existing native and shared
inputs. Only the isolated SR comparison supplies the optional map proposal.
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
