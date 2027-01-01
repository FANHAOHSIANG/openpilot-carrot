# CAN receive lab

This lab measures conversion of received cereal CAN events to the Python list used by card. Only the receive-side adapter and a diagnostics tag change. Vehicle controls, safety parameters, DBC signal parsing and CAN transmission are untouched. The extension is opt-in and is not bundled into an install or deployed by CI.

## Verification

The workflow builds Linux ARM64 and x86-64 modules separately for these source schemas.

* HUD at `9dc25feb1299374f1b9b96a3dd0ac6965b57ba2f`
* Long-running tests at `d5567eda365ac1cd386a3cc9c434b0e229ea55bd`

It checks randomized CAN and CAN FD inputs, multiple events per call, invalid flags, malformed messages, reference fallback, isolation of sendcan and the plan-age regression in the target code. The latter evaluates only the original readiness expression and its age assignment with simulated frame counters.

The extension uses Python's stable ABI and requires CPython 3.10 or later. For offline tests, use a Linux checkout of the selected target with capnproto, pycapnp 2.3.0, Rust 1.94.0 and the lab tools directory. The workflow shows all build commands. No routes, vehicle identifiers, credentials or device connection are required. ARM64 CI is not a C4 device validation.

## Fallback

Without the matching optional module and explicit process opt-in, the reader keeps the original implementation. A new process starts in reference mode by default. When testing the extension, the first 32 non-empty calls are checked against the Python output and return that reference. A disagreement during warmup or a decode exception disables the extension for that process. The runtimeTiming card record uses can_rx_backend to distinguish checking, rust, fallback, unavailable, mismatch and python. The existing can_backend denotes the separate DBC-level implementation. Post-warmup calls are not shadowed.

Regenerate and retest against changed schemas. The module is not a complete vehicle interface or a model backend. No vehicle safety or device performance claim is implied.
