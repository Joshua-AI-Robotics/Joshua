# MCP adapters

Follow the repository [AGENTS.md](../../AGENTS.md) and
[coding guidelines](../../AGENTS.md#coding-guidelines). This file owns the rules and architecture
contract for `tools/mcp/`; child directories inherit it unless they add local rules.

## Architecture contract

This directory owns bounded stdio adapters and read-only observation readers.
C++ parsing/`ValidateConfig` owns config acceptance; factory tables own software
discovery; curated model support and historical test records remain distinct.
NodeManager owns runtime processes and snapshot publication. MCP consumes those
contracts through thin adapters and never initializes drivers, commands devices,
launches/stops a robot, or turns missing/stale observations into permission to move.

Keep tool-selected paths confined to the configured root. Tool arguments cannot
choose helper executables or metadata sources. Preserve bounded input/output,
helper deadlines, cancellation/reaping, and one-helper admission behavior.
Runtime snapshots preserve source identity, receipt freshness, and provenance
limitations. Do not equate process readiness, protocol acknowledgment, historical
hardware evidence, or publication timestamps with current physical readiness.

## Verification

Use the existing SDK stdio, helper-process, path-confinement, observation, and
catalog tests in [BUILD](BUILD). Exercise malformed/oversized data, cancellation,
missing/stale sources, and independent model/test-history failures. Run the
changed `//tools/mcp:..._test` targets in both Docker test stacks. Follow [README.md](README.md) for setup smoke checks; do not launch an operator's robot to test an adapter.

## Operating reference

Read [README.md](README.md) before changing tool behavior, report schemas,
startup, or lifecycle handling. It owns the usage and detailed interface contracts.
Keep this file focused on directory rules; update the reference for operational details.

## Integration boundary

Before MCP exposes an operation, its implementing subsystem must define and test
inputs, outputs, state transitions, cancellation, errors, observability, and limits.
Adapters use that established interface, including ROS topics/services/actions
where appropriate, rather than adding another runtime or opening hardware drivers.
Joshua must continue to work through protobuf configuration and the normal launcher
without MCP. Capability claims must match merged implementations and their recorded
evidence; configured components do not imply a verified composed task.

## Typed observation contract

See [the reference](README.md#typed-observation-contract).

## Optional runtime observations

See [the reference](README.md#optional-runtime-observations).

## Optional configured camera image

See [the reference](README.md#optional-configured-camera-image).

## Live ROS topic inspection

See [the reference](README.md#live-ros-topic-inspection).
