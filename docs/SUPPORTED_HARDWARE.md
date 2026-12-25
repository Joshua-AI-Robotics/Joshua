# Hardware integration catalog

The [hardware catalog](hardware_catalog/) contains one authoritative JSON file per
device or board, including integration details and complete validation history.
Integrated denotes verified implementation and reviewed Joshua-system validation,
not source presence or safety certification. Device software records use the
same policy in [software](hardware_catalog/software/).
See [catalog contribution guidance](hardware_catalog/AGENTS.md).

CLI: `bazel run //tools:hardware_catalog_cli -- --query devices` lists devices;
`--query history` reads their tests. Agents can also read
`docs/hardware_catalog/*.json` directly.
