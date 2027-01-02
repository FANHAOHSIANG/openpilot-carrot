# Native onroad UI for 1221 HUD

Integration starts at review commit `95ab1e913bc4f79ea4747317d8e46f7dcf019d25` with the staged renderer from ajouatom/openpilot `8588633c59b3497fc977d2a13a5567adffd2c802`. The merge includes both 1221 updates through `e2d5740678d51a6216d36e616f0e3c8887269a61`.

* An unset preference selects Modern on C4 (mici) and legacy elsewhere. An explicit 1221 or Modern selection survives upgrades. Invalid values select legacy. C4 stores the choice while parked with ignition off and applies it on the next UI start. Carrot Vision can remain enabled. Modern samples the already displayed road panel only for a current Web viewer. The Python host requests at most one frame per 400 ms. A nonblocking GPU fence, a 350 ms request deadline and one JPEG worker bound the preview workload. The existing SR camera reader, WebRTC and the recorder stay independent. A failed compatibility check or failed host initialization also selects legacy.
* The C4 overlay consumes steering source, PRE and the paired local Mac scene. A takeover alert has priority. Turn guidance hides the Mac inset. Missing corner-blocked fields remain unavailable on this schema. Existing blind-spot inputs remain in use.
* The renderer uses the checkout's schemas. Keep the strict manifest, ABI and shared source checks. No control, model, safety or schema changes are needed for the renderer. Keep route data, screenshots and local paths out of commits.

## Reproduction

Run inside `openpilot/selfdrive/ui/onroad_native` using Rust 1.94.1 with Cap'n Proto, FFmpeg, EGL, GLES and a C++ toolchain. The full suite needs VisionIPC Unix sockets and NV12 buffer import.

```sh
cargo fmt --all --check
cargo clippy --locked --offline --workspace --all-targets -- -D warnings
CARROT_REQUIRE_GLES=1 cargo test --workspace --locked --offline --no-fail-fast
python3 tools/input_hash.py check prebuilt/aarch64 --arch aarch64
cargo run --locked --offline -p replay --example hud1221 -- "$PRIVATE_SEGMENT.rlog"
```

Supply a decompressed rlog with a sibling .qcamera.ts file. This check aligns preview video from the first road camera event at 20 Hz, renders C4 on CPU and compares every 100th frame from index 50 using offscreen GLES. Each segment starts with fresh state. It cannot validate real-time performance, camera IPC, physical display latency, vehicle response or controller behavior. Use the synthetic test in crates/replay/tests/hud1221.rs for alerts and PRE cases absent from the recording.

Cloud camera tests use Linux VisionIPC and Mesa. The physical C4 DRM panel, camera concurrency, power consumption and memory headroom still require on-device validation.
