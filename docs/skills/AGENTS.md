# Skills

Follow the repository [instructions](../../AGENTS.md) and applicable ancestor
`AGENTS.md` files before changing or running this subsystem.

Repo-owned **skills** — procedural playbooks that both coding agents and humans
follow to do a recurring Joshua task the same way every time. This directory is
the **single source of truth**; `scripts/install-skills.sh` links each skill
into the agent skill directories that are actually indexed, so an agent can
invoke it.

These are Joshua's own skills, named `joshua-*`. Their canonical procedures
live under `docs/skills/` and link to the current directory contracts.

## Index

| Skill | Use it when | Audience |
|-------|-------------|----------|
| [joshua-onboarding](joshua-onboarding/SKILL.md) | Onboarding to Joshua for any use case (env setup, sim, hardware, AI, ROS 2, UI, docs, runtime observation) | agents + humans |
| [joshua-guided-integration](joshua-guided-integration/SKILL.md) | Configuring existing hardware, adding a hardware component/driver, or updating `docs/hardware_catalog/` | agents + humans |
| [joshua-add-subsystem-doc](joshua-add-subsystem-doc/SKILL.md) | Adding or filling in a subsystem `AGENTS.md` (or nested `AGENTS.md`) | agents + humans |

## How skills work here

- **Source of truth:** each skill is a directory `joshua-<name>/` holding a
  `SKILL.md` (the executable entrypoint) and an optional `references/` folder
  for templates, examples, and checklists.
- **Invocation:** run `scripts/install-skills.sh` once in your environment to
  link every `joshua-*` skill into the skill directories your agents read.
  Supported targets: Codex (`$CODEX_HOME/skills`), Claude Code
  (`~/.claude/skills`), Gemini/Antigravity (`~/.gemini/config/skills`), and
  generic agent directories (`~/.agents/skills`). By default it installs only
  for agents whose parent directory already exists; pass
  `--target <codex|claude|gemini|agents|all>` to create and install a target
  explicitly on a fresh machine. Placement under `docs/` alone does **not** make
  a skill discoverable — the install step is what does.
- **Discovery in context:** a skill is referenced from the subsystem docs where
  it applies (for example, a hardware-bring-up skill would be linked from the
  relevant `AGENTS.md`/`AGENTS.md`), so an agent touching that area meets it
  just in time — rather than every agent loading a global list on every task.

## Authoring a skill

1. Create `docs/skills/joshua-<name>/SKILL.md` with frontmatter and a body:

   ```markdown
   ---
   name: joshua-<name>
   description: <one line — when to use this skill>
   ---

   # <Title>

   ## When to use
   ## Steps
   ## References
   ```

   Keep `SKILL.md` terse and procedural — it is the artifact agents execute.
   Put human orientation and background in this AGENTS.md, not in each skill.

2. Put any templates or examples under `joshua-<name>/references/` and link to
   them from the skill.
3. Add a row to the [Index](#index) above.
4. Reference the skill from the subsystem doc where it applies.
5. Install the checker dependency with `python3 -m pip install PyYAML==6.0.2`,
   then run `hooks/skills_doc_check.sh` — it is blocking in CI and verifies
   frontmatter, indexing, and that every link inside the skill resolves.

The header must be valid YAML. Both `name` and `description` must be nonempty
strings, and `name` must match the directory name. Quote descriptions containing
`: ` (a colon followed by a space), or use a YAML block scalar.

Run `python3 hooks/skills_framework_test.py` to test the checker and installer
in temporary directories, including both supported assistants and preservation
of existing installations.
