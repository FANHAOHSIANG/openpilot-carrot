# 1221 Native UI — isolated source candidate

Base: 06ac1579c3f52f682963af6106b8129766c9f128
Upstream: ajouatom/openpilot@8588633c59b3497fc977d2a13a5567adffd2c802

This candidate stages the upstream native UI source, assets and vendored dependencies only. No upstream prebuilt directory or manifest is included. No boot path, renderer selection, vehicle control, safety, cereal schema, Web server, model, settings or existing 1221 files are changed. No deployment.

Known compatibility blockers: CarState, ControlsState and CarrotMan schema declarations differ between the pinned source and base. The upstream ingest build generates bindings from the checkout schema. A qualified maintainer must verify the display-only data contract, schema compatibility, source build, ABI manifest, legacy fallback and offline replay before any runtime integration. Preserve existing compatibility checks; do not use the upstream binary. Web integration remains separate and pending.

Status: source staging only. Rust/ARM64 compilation and replay not performed. This is not an installable or validated driving build.
