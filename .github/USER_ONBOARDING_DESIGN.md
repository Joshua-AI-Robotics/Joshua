# Joshua user onboarding

**Design proposal for team review · Updated December 24, 2026**

**Run one command. Open your project. Ask your assistant for help.**

> I plugged in my robotic arm. Can you help me get it working?

The first answer should give you a useful next step without asking you to choose an assistant or set up Docker.

The website installer and `master` release branch are still pending. The commands below are for review only.

## AX, DX and UX are first-class design goals

| Experience | What Joshua should make easy |
|---|---|
| **Agent experience (AX)** | Find the right tool, interpret its result and explain what’s still unknown or needs permission. |
| **Developer experience (DX)** | Add and test a device once. Reuse that integration across assistants. |
| **User experience (UX)** | Describe a task in plain language. Answer only questions that change the next step. |

We weigh all three equally. If a shortcut for one group creates work for another, the design should explain why.

## 1. First use

The website’s **Get Joshua** button copies one command. Show its prerequisites, installer version and source alongside a plain Git option and a contributor link.

**Proposed command for Bash with curl and Git (not live)**

```bash
(script=$(curl -qfsSL --proto '=https' https://joshua-ai-robotics.org/install.sh) && test -n "$script" && bash -c "$script")
```

On a clean machine with these prerequisites, setup asks **zero questions**. It finds or creates one installation per user per machine, links shared skills for each supported assistant it detects and checks the links. Each assistant keeps its own trust and permission prompts.

Start with **Codex and Claude Code**. Keep the guides and CLI usable by other assistants, including GitHub Copilot and Cursor. Verify each integration before advertising automatic setup.

<details>
<summary>What users see after installation and how to use Git instead</summary>

```text
Joshua checkout ready at ~/Documents/GitHub/Joshua-AI-Robotics
Verified 3 user-level skill links for each of Codex and Claude Code.

Open your project in Codex or Claude Code and ask
“I plugged in my robotic arm. Can you help me get it working?”
```

Report actual link counts and paths. Confirm discovery inside each assistant. If a client is missing or links fail, print the absolute path to `docs/skills/joshua-onboarding/SKILL.md` and suggest asking the assistant to read it within its workspace permissions.

**Without Bash or curl**, reuse an existing checkout or run this from the desired parent directory once `master` ships.

```text
git clone --depth 1 --single-branch --branch master https://github.com/joshuarobotics/Joshua.git Joshua-AI-Robotics
```

A plain clone provides readable skill files on any OS or CPU. It skips registration, MCP setup and automatic update checks.

</details>

### How the assistant responds

Use the user’s stated goal. If it’s unclear, ask one question. Reading and drafting require no host checks. If a task can’t run on this machine, explain what’s missing and keep helping with the files.

| User wants to… | Assistant’s next step |
|---|---|
| Check hardware support | Compare guides, driver factories and catalog history. Distinguish implemented support from physical test results. |
| Set up a device | Find a compatible driver and preset. Validate offline before any physical checks. |
| Edit a preset or add a driver | Follow [guided integration](../docs/skills/joshua-guided-integration/SKILL.md). Use Docker and Bazel for compiled inspection, validation, builds and tests. Report skipped checks. |
| Try a simulation | Inspect the full preset for physical endpoints. Explain the environment and prepare only the dependencies needed to run it. |
| Observe a running robot | Check the existing connection first. Offer local Model Context Protocol (MCP) setup if needed. Camera access requires separate consent. |

### Example · Setting up a robotic arm

Use the model, aliases and available OS metadata without opening devices. The [SO-100 preset](../config/config_preset/so100/teleoperate.pbtxt) uses the same servo IDs on both buses. If their roles are unclear, ask which bus connects to the leader.

**If a driver fits**, adapt the closest preset in the user’s project. A missing catalog entry doesn’t rule out support. Offer registration as an option.

Validate the exact file after every edit. The default [Compose setup](../docker-compose.yml) mounts the Joshua checkout. For an external preset, mount the selected file read-only and pass its container path to `joshua_validate_config`. Report the source path and result. If validation fails or can’t run, keep the draft, explain why and stop before hardware access.

**If support is missing**, ask before making changes.

> I couldn't find a matching driver for this model. Would you like me to walk you through registering it with Joshua?

If the user accepts, follow the guided integration workflow in a contributor checkout (§3). If none exists, explain how to prepare one and continue planning without touching the shared installation.

1. Confirm the model and revision in the manufacturer’s docs. Check available SDKs and reuse existing components.
2. Add or update the [device record](../docs/hardware_catalog/AGENTS.md). A candidate can precede a driver. If requested, implement missing support, link the driver and preset, and test the catalog, configuration and code.
3. Offer physical verification separately. Record actual runs, including setup, failures and limitations. Identify untested cases.
4. Offer to contribute the record and integration together. Publish only on request.

**Registration grants no hardware access.** Even [opening a serial port](../docs/JOSHUA_WIRE_VALIDATION.md#safety-and-scope) can reset a board. Before any probe or physical run, explain the effects. The [hardware rules](../AGENTS.md#hardware-safety--read-this-first) require the user to request the action and confirm the setup in the current turn. Firmware flashing remains a separate, human-initiated step.

## 2. Design decisions and trade-offs

| Choice | Benefit | Trade-off |
|---|---|---|
| Repository-owned Bash installer | One command checks prerequisites and reuses a checkout. | Running a remote script requires trust in the website. Keep the Git fallback. |
| Shallow clone of `master` | Less history to download. Code, presets and skills stay together. | Current files still take space. Versions vary by install date. Contributors may need full history. |
| Shared user-level links | Switch projects or assistants without repeating setup. | Updates affect every project. Moving the checkout requires repairing links and registrations. |
| Check on use, update on request | Git versions code and skills together without a plugin or background service. | Idle installs can fall behind. Apply updates between sessions. |
| Set up Docker, ROS and GPU tools only when needed | Users can explore Joshua immediately. | First use takes longer. Explain setup costs and ask before privileged changes. |
| Include the local MCP server and activate it on request | Assistants can observe a running robot through a read-only connection. | Users must approve setup and select a data source. |
| Communicate locally over stdio | No inbound port, cloud service or always-on daemon is required. | Remote MCP access is out of scope. |

Revisit `uvx` or `npx` if updates and removal outgrow the shell installer. Both add a prerequisite and a release workflow.

Compatibility with the Model Hardware Standard (MHS) is a future goal. The integration approach remains open.

## 3. Checkout and update behavior

**Destination.** Use `~/Documents/GitHub/Joshua-AI-Robotics` as the default local folder. The Git remote is [`joshuarobotics/Joshua`](https://github.com/joshuarobotics/Joshua).

### Reuse before cloning

Run one setup at a time across clients. Onboarding, updates and MCP share a record of the canonical path and whether the installer manages updates.

1. Verify the recorded checkout. Opening another project or source clone never switches the installation.
2. Without a record, look for one verified root shared by existing Joshua skill links and MCP registrations.
3. On first setup, honor an explicit destination. Otherwise check the default, then `~/Joshua`. Reuse a verified checkout in place.
4. If no installation exists, clone once at the selected destination. Never scan the home directory. Record the verified path before linking clients so interrupted setup can resume. A rerun can add newly detected clients.

**Conflicts or missing paths.** Stop before cloning or overwriting anything. Show the recorded path, requested destination and conflicting registrations. Confirm a replacement before repairing Joshua-owned entries. Preserve MCP choices, unrelated settings and local work. Verify repaired links. If no copy remains, offer an explicit reinstall at the recorded path.

<details>
<summary>Checkout verification and contributor workflow</summary>

- **Verify identity.** Check the expected files and GitHub host, owner and repository for SSH or HTTPS origins. Confirm any former organization name resolves to the same repository. Leave remotes unchanged.
- **New install.** Run the shallow clone from §1 into a temporary sibling directory. Verify `master` and the skill files before moving it into place. Never overwrite a directory. Print the commit SHA and clean up only this run’s temporary files. Explain how to retry if the branch is missing.
- **Existing install.** Preserve the branch, worktrees and local edits. Never pull, reset, stash or silently upgrade during onboarding. Explain how to recover from an incomplete or unrelated checkout or update missing skills.
- **Contributors.** Offer a separate full-history clone of `develop`. Never deepen a shallow clone automatically. Contributors can run `git fetch --unshallow` and explicitly fetch any other branches needed for comparison.

</details>

### Check automatically, update on request

Only installer-created checkouts receive managed updates. Store the installed commit and check results in Git metadata. Installer reruns, onboarding requests and MCP startup share a check. Opening a folder alone does nothing.

- **Check.** Run `git ls-remote --exit-code origin refs/heads/master` against the verified origin. Serialize checks and cache successful results per checkout and origin for 24 hours. Compare the cached SHA with `HEAD` on every use.
- **Offline or missing branch.** Keep working locally. Report freshness as unknown, retain the last success timestamp and back off. Use a short timeout and disable credential prompts.
- **Different SHAs.** Show the update command in the installer or onboarding response without assuming which revision is newer. Leave files and sessions untouched. Never block MCP startup on Git or write notices to protocol stdout.

**Apply between sessions.** Run the proposed `./scripts/joshua-update.sh` from the checkout root. It verifies the origin and fetches `master` without using the cache. Validate the new skills before switching. Only fast-forward a clean, managed `master` at the last installed commit. Stop for local changes, other branches, linked worktrees, divergence or uncertain ancestry. Explain why without resetting or stashing user work.

Reconcile only Joshua-owned skill links, including additions, renames and removals. Record both SHAs, refresh the cache and ask the user to reopen the assistant. On failure, identify the last working revision and explain how to recover at the recorded path. Defer MCP refresh until the next observation.

**Remove Joshua.** Disconnect opted-in clients and remove only verified Joshua links and the installation record. Leave the checkout in place.

<details>
<summary>Installer download and trust</summary>

Allow HTTPS redirects only. Serve `Content-Length` so curl detects short transfers. Hold the small script in memory and pass it to `bash -c` only after a successful, nonempty download. It must fit in one argument and resolve files from the verified checkout.

A successful download and checkout SHA don’t authenticate the installer. Publish the versioned script and separate verification instructions, such as an [artifact attestation](https://cli.github.com/manual/gh_attestation_verify) with the expected repository and workflow. Never request `sudo`, install system packages or edit shell startup files during onboarding.

</details>

## 4. Skill discovery and compatibility

Adapt the [skill installer](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/scripts/install-skills.sh#L126-L159) to link three directories under `docs/skills/` at user scope. Each skill lives at `docs/skills/<name>/SKILL.md`.

- `joshua-onboarding`
- `joshua-guided-integration`
- `joshua-add-subsystem-doc`

| Client | Example user-level link | Target under the shared installation |
|---|---|---|
| Codex | `~/.agents/skills/joshua-onboarding` | `docs/skills/joshua-onboarding` |
| Claude Code | `~/.claude/skills/joshua-onboarding` | `docs/skills/joshua-onboarding` |

For new installs use the [documented Codex user directory](https://developers.openai.com/codex/skills/). Also check `$CODEX_HOME/skills` (default `~/.codex/skills`), where `--target codex` currently writes. Reuse working links. Confirm migrations and verify targets without duplicating skills or using `--force`. Report conflicts and preserve personal files, foreign links and unrelated clients.

Read Joshua guides from the installation and user files from the workspace. Never install a second copy there. If linking fails, use the direct paths in §1.

## 5. Local MCP server and runtime attachment

**Joshua ships with a local, read-only MCP server. Activation is optional.** Users can [explore Joshua and configure hardware](https://github.com/joshuarobotics/Joshua/pull/203) without activating it. Offer setup when they ask to observe a running robot.

Once enabled, each assistant starts `scripts/joshua_mcp.sh serve` on the user’s machine. The script runs the server in Docker and communicates over standard input and output (stdio). Connecting alone doesn’t confirm the robot’s state. Disconnecting leaves the robot runtime unaffected.

The [current setup](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/docs/MCP_SETUP.md#L37-L40) requires Ubuntu 22.04 or 24.04 on x86-64, Python 3, Docker Engine and Compose v2+. These requirements apply to local observation. Builds and simulations have their own prerequisites.

| Stage | Today | Proposed behavior |
|---|---|---|
| Prepare | `joshua_mcp.sh doctor` checks readiness. `setup` prepares Docker and checks the protocol. | Explain cost, ask permission and reuse working artifacts. |
| Register | Setup also installs global skills. | Leave skills to onboarding. Register `joshua` at user scope with the same absolute launcher path in each client. Reuse matching entries. Ask which client only if detection fails. Preserve other servers, including NVIDIA’s. |
| Attach | Packaged setup reports `not_attached`. The standalone server accepts a snapshot directory. | Test access before saving the selected read-only mount. |
| Verify | `get_runtime_status` can return `UNAVAILABLE` after a successful handshake. | Report registration, connection, source, age and phase separately. |
| Refresh | Code or image changes may require reconnection. | Offer refresh on the next observation request. Preserve working artifacts on failure. |

<details>
<summary>How to verify the server, snapshot access and runtime state</summary>

### 5.1 Verify the server in the user’s project

Check the active `joshua` entry in the user’s project, including project and managed overrides. Keep the workspace path separate from the installation root. Do this before registration or connection, on first use per workspace and after settings change. Compare enabled state, stdio, launcher path, arguments and environment with the [expected registration](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/scripts/mcp_setup.py#L17-L39).

If a different server wins, the entry is disabled or identity is uncertain, skip the call. Preserve overrides, explain the conflict and recheck after repair. Skills remain available.

### 5.2 Check snapshot access

The [default Compose runtime](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/tools/mcp/AGENTS.md#L224-L240) runs as root. The [packaged reader](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/scripts/mcp_runtime.py#L406) usually runs as the user. A read-only mount can still fail ownership checks.

Test the selected read-only mount as the reader inside its container. The directory and any snapshot file must be private and owned by the reader’s effective UID. Pin the directory and enforce the [reader's file, boot and clock checks](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/tools/mcp/snapshot_observer.py#L292-L377) on attachment and every read. Explain UID or clock mismatches. Never loosen permissions, elevate the reader or substitute the previous attachment. Preserve it on failure.

The launcher writes to `--observation_dir`. The standalone reader uses `--observation-dir`. If no source exists, explain what’s missing. Never start or restart a robot for observation. Snapshots exclude simulation. Camera access requires separate consent.

### 5.3 Report what the snapshot proves

Bind the source to its runtime `instance_id`. Report unverified identity explicitly and never follow a restarted instance automatically.

The launcher [publishes a final snapshot](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/launcher/node_manager/node_manager.cc#L883-L927). Even `status_code=OK` and `availability=fresh` can describe a stopped runtime. Always report age and `data.phase`.

- `monitoring` describes the last publication. Current physical readiness remains unknown.
- `shutdown_requested` and `monitor_finished` never count as live.
- Label stale data as historical. Missing, invalid, unexpected or unknown-phase snapshots cannot confirm current state.

</details>

## 6. Rollout and acceptance criteria

1. **Start with the skills.** Ask about the user’s goal before preparing Docker. Test the first prompt in both clients from a separate project without MCP.
2. **Publish the installer** once `master` contains the skills and first-use checks pass. Test both commands in their intended shells and skills-only use on Linux, macOS and Windows without Docker. Replace conflicting website instructions with the development guide. Keep the Git fallback.
3. **Ship MCP improvements independently.** Test registration and read-only attachment with fixtures. Keep standalone observation available.

### Three checks for the first release

| Release check | Expected result |
|---|---|
| **AX** · Ask each assistant “Can Joshua work with an SO-100?” with Docker absent, MCP disconnected and no hardware | Each assistant identifies the matching preset, distinguishes software support from physical verification and suggests a next step without device access or host changes. |
| **DX** · Add a test model that reuses an existing driver in a contributor checkout | A developer follows the integration guide, validates the record and preset, and confirms both assistants find the same configuration in that checkout without client-specific edits. |
| **UX** · Start with the prerequisites, one or both supported clients and no Docker | A new user runs one command and gets a useful answer in their own project. No assistant picker, manual configuration or second setup command. Every installed supported client discovers the shared skills. Installation writes no project files. |

<details>
<summary>Installation and recovery (10 checks)</summary>

| Release check | Expected result |
|---|---|
| No supported client detected | Report the checkout path and how to read the onboarding instructions directly. Do not report successful client registration. |
| No Bash or curl | The Git command gets the skills in one step without running the installer. |
| Symlinks unavailable | All three canonical files remain readable. An explicit first prompt works without host setup or privileged changes. |
| Fresh clone of `master` with working links | `git rev-parse --is-shallow-repository` returns `true`, the current branch is `master`, the printed SHA matches `HEAD`, and all installed user skill links resolve to that checkout. |
| Repeat setup from another project or simultaneous setup in two clients | One recorded installation, no duplicate clone, no changes to existing branches, worktrees or local edits. |
| Missing recorded path or conflicting registrations | Display the conflict without creating a second installation. Confirm repair before changing any paths. |
| HTTP error, redirect to HTTP, short transfer or empty download | Exit with a nonzero status without running the installer. |
| Successful download, direct or via HTTPS redirect | Run the installer once and return its exit status, including failures. |
| Missing Git, missing `master` or occupied destination | A specific recovery message, no false success and no lost user files. |
| Existing Codex skill in the legacy directory | One discoverable skill per name after a rerun. No duplicate user links or unapproved replacements. |

</details>

<details>
<summary>Hardware and registration (6 checks)</summary>

| Release check | Expected result |
|---|---|
| Unlisted model with a compatible driver | Reuse the driver and offer optional catalog registration. No new driver or hardware access is required to draft the configuration. |
| Ambiguous leader and follower buses | Ask for the missing mapping without opening either port or assuming roles from port order. |
| No matching driver, walkthrough declined | Explain the gap and stop without creating files or contacting hardware. |
| Project preset and bundled example share a filename | An invalid project preset fails validation even when the example passes. An unavailable mount leaves the draft unverified. Neither case permits device access. |
| Registration accepted, no contributor checkout available | Offer the contributor setup and continue planning. No automatic clone or changes to the shared installation. |
| Registration accepted, no physical test performed | Validate the candidate record in a contributor checkout. Leave physical test history empty for a new model, preserve the shared installation and publish nothing. |

</details>

<details>
<summary>Updates (5 checks)</summary>

| Release check | Expected result |
|---|---|
| Onboarding and MCP start concurrently | One remote check per 24-hour window after success. The MCP handshake completes without waiting for Git. |
| Offline or missing remote branch on repeat use | Existing checkout remains usable. Freshness is unknown and the previous success timestamp is unchanged. |
| Remote advances while an assistant is open | Detection leaves files untouched. An explicit update between sessions fast-forwards an eligible checkout. |
| Explicit update on a modified, divergent or contributor checkout | No branch or worktree changes. The user receives a specific explanation. |
| New, renamed or removed skill | After reopening, the canonical files and any supported discovery paths reflect the updated skill set without Docker. |

</details>

<details>
<summary>Optional MCP observation (6 checks)</summary>

| Release check | Expected result |
|---|---|
| Host outside local MCP support | Skill guidance works. A request for local MCP explains the host requirement without blocking further skill use. |
| Existing unrelated MCP servers | Activating Joshua preserves all other server entries. Each opted-in client uses the same Joshua launcher. |
| Installation A is valid but workspace B overrides `joshua` | Block observation in B without invoking either server or modifying the override. Verify the matching case in a clean workspace. |
| Private snapshots with matching and mismatched UIDs | A matching reader can read a valid fixture. A nonroot reader rejects a root-owned `0700` directory or wrong-owner file and preserves prior settings. |
| One-second-old snapshots for all three phases | Age stays fresh. The final two phases report shutdown requested or monitoring ended. A different instance is never reported as the selected runtime. |
| MCP unavailable, stale, fresh or denied | Each condition is distinguishable. No implicit camera access, hardware launch or host modification. |

</details>

**Pilot.** With consent, measure time from copying the command to the first useful answer, completion without help and where users get stuck. Time the first live observation separately. Set targets after collecting a baseline.

## References

The implementation baseline is [Joshua at 8ee6565d](https://github.com/joshuarobotics/Joshua/tree/8ee6565d3ef0f486b08d0439440d996792daa81c). This document proposes changes for review. The linked operating guides remain authoritative for current behavior.

- [Getting started](https://github.com/joshuarobotics/Joshua/blob/develop/docs/GETTING_STARTED.md) and [hardware safety](https://github.com/joshuarobotics/Joshua/blob/develop/AGENTS.md#hardware-safety--read-this-first)
- [Onboarding workflow](https://github.com/joshuarobotics/Joshua/blob/develop/docs/skills/joshua-onboarding/SKILL.md) and [repository skills](https://github.com/joshuarobotics/Joshua/blob/develop/docs/skills/AGENTS.md)
- [MCP setup and recovery](https://github.com/joshuarobotics/Joshua/blob/develop/docs/MCP_SETUP.md), [registration implementation](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/scripts/mcp_setup.py#L356-L412) and [snapshot contract](https://github.com/joshuarobotics/Joshua/blob/develop/tools/mcp/AGENTS.md#optional-runtime-observations)
- [Website entry point](https://github.com/joshuarobotics/Joshua-AI-Robotics.github.io/blob/main/index.html#L63-L72) and [existing website setup guide](https://github.com/joshuarobotics/Joshua-AI-Robotics.github.io/blob/main/docs/getting-started.html#L125-L142)
- Client discovery rules for [Codex](https://developers.openai.com/codex/skills/) and [Claude Code](https://code.claude.com/docs/en/skills)
