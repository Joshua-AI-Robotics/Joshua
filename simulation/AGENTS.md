# MuJoCo engine

Follow the repository [instructions](../AGENTS.md). Keep simulation isolated
from hardware, ROS process management and device ownership.

Standalone callers import [MuJoCoEngine](mujoco/engine.py) through
`//simulation/mujoco:engine`. Supply a [SimulationConfig](proto/simulation.proto)
with a model path, step physics explicitly and close the engine on exit.
Use `//simulation:sim_models` for scene assets supplied by the caller's package.
Use hardware-free fixtures to check state, timing and cleanup.

The robot launcher rejects simulation jobs. The previous interactive, passive,
offscreen and Isaac launch commands and bundled example scenes were removed.
The protobuf remains available for standalone tools.
