# Hardware integration catalog

The [hardware catalog](hardware_catalog/) contains one authoritative JSON file per
device or board, including integration details and complete validation history.
See [catalog contribution guidance](hardware_catalog/AGENTS.md).

CLI: `bazel run //tools:hardware_catalog_cli -- --query devices` lists devices;
`--query history` reads their tests. Agents can also read
`docs/hardware_catalog/*.json` directly.
