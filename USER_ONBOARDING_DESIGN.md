# Joshua onboarding

**One command. Then ask your preferred AI assistant.**

> I plugged in my robotic arm. Can you help me get it working?

## AX, DX and UX are first-class goals

| Experience | How we know it works |
|---|---|
| **Agent (AX)** | The assistant finds the right driver and explains what it can verify without touching the robot. |
| **Developer (DX)** | A developer adds and tests a device once. Every supported assistant can use that integration. |
| **User (UX)** | A new user gets a useful answer in their own project without a second setup command. |

## What one command does

**Proposed command for Bash, curl and Git.** The website installer isn’t live yet.

```bash
(script=$(curl -qfsSL --proto '=https' https://joshua-ai-robotics.org/install.sh) && test -n "$script" && bash -c "$script")
```

- **Install once.** Reuse one checkout per user across projects. New installs use a shallow clone of `master`. Keep developer checkouts separate.
- **Detect assistants.** Set up shared skills for Codex and Claude Code automatically. For other assistants, show where to find the guides and command-line tools.
- **Keep skills current.** Check for updates on use, cache successful checks for 24 hours and update code and skills together on request.

Exploring Joshua works without Docker, ROS or a GPU. Prepare those tools only when a task needs them. Local MCP is optional and read-only for observing a running robot.

## How Joshua handles hardware

**If a driver fits**, reuse the closest preset and validate the user’s actual configuration. If two [SO-100 arms](config/config_preset/so100/teleoperate.pbtxt) are connected and their roles are unclear, ask which is the leader.

**If no driver fits**, offer to [walk the user through registration](docs/skills/joshua-guided-integration/SKILL.md). Reuse existing components, add what’s missing and record test results. Contribute upstream only on request.

**The user decides when hardware runs.** Stop if validation fails or can’t run. Even after it passes, explain the action, get permission and confirm the [hardware setup](AGENTS.md#hardware-safety--read-this-first) before probing or moving the robot. Firmware flashing is a separate, human-initiated step.

## What ships first

Test the first prompt in both assistants from an unrelated project, without Docker or hardware. Publish the installer once those checks pass and `master` includes the skills. Compatibility with the Model Hardware Standard (MHS) is a future goal.
