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
