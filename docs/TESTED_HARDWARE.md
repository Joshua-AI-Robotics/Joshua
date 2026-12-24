# Hardware validation history

Validation history now lives inside each [device file](hardware_catalog/),
with setup, specification, measurements, evidence, tester and reviewer attribution.
See [catalog contribution guidance](hardware_catalog/AGENTS.md).

CLI: `bazel run //tools:hardware_catalog_cli -- --query history` queries the
history. Agents can also read `docs/hardware_catalog/*.json` directly.
