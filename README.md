# Joshua

Joshua is a ROS 2 robotics framework. A single text preset (`.pbtxt`) describes
the robot and what it should do. The launcher reads that preset and starts the
configured ROS 2 nodes or simulator.

## Start with your coding agent

Paste this into the agent you already use. It can read the
[onboarding skill](docs/skills/joshua-onboarding/SKILL.md) as ordinary Markdown.
No skill installation or MCP server is required.

```text
Help me get started with Joshua. Use my existing checkout. If I don't have
one, run git clone https://github.com/Joshua-AI-Robotics/Joshua.git and
work from the Joshua directory. Read AGENTS.md and follow
docs/skills/joshua-onboarding/SKILL.md directly, even without a skill loader.
If that file is missing, tell me which revision you found and stop.

Ask what I want to do only if I haven't said. Do the task and show me
what you verified. If I say “walk me through it”, pause at each checkpoint.
Leave host setup alone unless I ask. Never operate hardware or flash
firmware unless I explicitly ask and confirm the hardware is ready.
```

## Learn by following one motion

**[Trace a simulated SO-100 arm from preset to playback](docs/skills/joshua-onboarding/references/first-simulation.md)**

Change a playback setting, catch a typo, and follow the value into MuJoCo.
You can follow along yourself or with your agent. The core exercise needs
Docker on Ubuntu, with no robot, GPU, or display required.

[Host setup](docs/GETTING_STARTED.md) · [Architecture](docs/ARCHITECTURE.md) ·
[All guides](docs/AGENTS.md) · [Contributing](CONTRIBUTING.md)
