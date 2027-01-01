# C4 Vault USB transfer trial

This opt-in test mode keeps the existing USB NCM and DHCP setup but closes its inference listener. The attached USB host is trusted. Only use your own machine. Never expose the USB subnet to other clients. Phone requests go through a paired Vault 1.8 Mac. The USB endpoint only accepts a mode preference, never driving commands or reboot requests.

1. Start with working USB networking at 192.168.60.1. Use Park with assistance disabled. Stage transfer in Vault. Verify current remains normal. Reboot the C4 while parked. A process restart alone must not apply the setting.
2. Verify the local model starts, modelV2, drivingModelData and cameraOdometry remain valid, no JetLink inference session runs and no vehicle alerts occur. External HUD data may stop. Check USB loss/replug and memory, temperature, timing and download interruptions while stationary. Leave driving backup off until hardware validation. Software tests do not validate on-road behavior.
3. Select normal while parked and reboot to restore the prior selector. If USB is unavailable, move /data/media/0/carrot/models/vault-transport.json aside from a local maintenance session while parked and reboot. No model weights or saved selector choices are changed.

## Performance work queue

Reference https://github.com/joongyu01/openpilot-optimized . Vault 1.8 exports CPU core and process baselines from procLog. Next compare matched hardware, model, route, sample count and thermal conditions with backup off/on. Profile logging, IPC and traffic signal workers before evaluating individual Rust components. Validate output equivalence, timestamps, memory, frame drops and safe rollback offline before considering an opt-in port. No Rust runtime is merged in this change.

First profiling candidate: xiaoge_data. Check thread scheduling, wakeups and CPU residency across matched idle, driving, network and backup workloads. Do not disable services on the basis of a single segment.
