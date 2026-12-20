# Joshua

Joshua is a config-driven ROS 2 robotics framework where one protobuf `.pbtxt` file defines boards, actuators, sensors, AI policies, and operation modes.

## Add hardware or an actuator

Start directly from this checkout with any coding agent. You do not need a skill loader or MCP.

Example request — "Add a NEMA17 `lift` actuator on my ESP32 board using `STEP_DIR` channel 0 with `lift/position` and `lift/torque`."

Paste this prompt into your agent from the repository root.

```text
Read AGENTS.md and docs/skills/joshua-guided-integration/SKILL.md as ordinary Markdown, then help me with "<your request>".
Inspect the repository first and ask only for missing hardware facts.
Implement the software changes, verify the exact files you touched, and never modify the host, access devices, flash firmware, or launch the robot runtime.
If I ask to learn along the way, walk through one checkpoint at a time.
```

## Where to go next

- [Add an actuator walkthrough](docs/skills/joshua-guided-integration/references/add-actuator.md) — hands-on ESP32 NEMA17 example and new-driver guide
- [AGENTS.md](AGENTS.md) — canonical rules and hardware safety
- [Guided integration](docs/skills/joshua-guided-integration/SKILL.md) and [onboarding](docs/skills/joshua-onboarding/SKILL.md) — agent and human playbooks
- [Getting started](docs/GETTING_STARTED.md) and [documentation index](docs/AGENTS.md) — setup and full docs
