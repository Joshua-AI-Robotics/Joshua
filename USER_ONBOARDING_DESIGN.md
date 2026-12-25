# Joshua user onboarding

**Design proposal for team review · Updated December 24, 2026**

## AX, DX and UX are first-class design goals

**Agent experience (AX), developer experience (DX) and user experience (UX) carry equal weight in Joshua.** We evaluate every onboarding decision from all three perspectives. When a shortcut for one group creates extra work for another, we explain the trade-off and look for a simpler design.

| Experience | What good looks like in Joshua |
|---|---|
| **AX · Agent experience** | An assistant can discover what Joshua supports, choose the right tool and interpret its result. It can explain what it verified, what remains unknown and when it needs permission. |
| **DX · Developer experience** | A developer can reuse a driver, add support for a device and test the change through documented interfaces. One integration works across assistants without duplicating device logic for each client. |
| **UX · User experience** | A user can describe a task in their own words and get a useful next step. Joshua handles routine setup and asks only for information or consent that matters to the task. |

For example, a developer maintains one SO-100 preset. Any supported assistant can find it. If two arms are connected and their roles are unclear, the assistant asks which arm is the leader. The user can answer without editing a configuration file.

**Status: proposed.** The website installer and release branch are still pending. The examples below are for design review. Publish the shortcut only after the first-use checks in §6 pass.

## 1. First use

**One command, then ask your assistant.** A first-time user should be able to copy one command from the website, open their project and ask “I plugged in my robotic arm. Can you help me get it working?” They can get started without learning ROS, Bazel, skills or MCP.

| When | What Joshua does |
|---|---|
| During installation | Check prerequisites, find or create one checkout per user per machine, link shared skills for every detected supported assistant and verify the links. Enable update checks on use for installer-managed checkouts. |
| At the first prompt | Use the task the user described. Explain what the checkout supports and give the next step without requiring a second setup command. Ask only for missing facts that change the answer. |
| When the task needs more | Explain any required tools or permissions. Defer Docker, ROS, Bazel and GPU setup until needed. Offer local read-only MCP only for live observation. Ask before privileged changes or active hardware access. |

Start with automatic setup for Codex and Claude Code. Keep the instructions and CLI usable by other assistants, including GitHub Copilot and Cursor, where supported. Verify each integration before promising automatic setup.

The homepage offers **Get Joshua** with one copy button and a plain Git alternative. Include the installer version, a link to inspect it and the prerequisites for each command. Keep a direct Git link for contributors.

**Proposed command for Bash with curl and Git (not live)**

```bash
(script=$(curl -qfsSL --proto '=https' https://joshua-ai-robotics.org/install.sh) && test -n "$script" && bash -c "$script")
```

On a clean machine with the listed prerequisites, the installer asks **zero questions**. The assistant retains its own workspace trust and permission prompts. If a prerequisite is missing, name it and explain how to retry. If no supported client is detected, print the direct skill path and explain how to use it. Never claim an assistant is configured based on a checkout alone.

**Without Bash or curl**, the website can offer this single Git command once `master` ships. If Joshua is already installed, use its existing files. Otherwise, run the command in the desired parent directory. A plain clone provides the skill files for direct reading on any OS or CPU architecture. It does not register skills, enable MCP or run automatic update checks.

```text
git clone --depth 1 --single-branch --branch master https://github.com/joshuarobotics/Joshua.git Joshua-AI-Robotics
```

**Example installer completion message**

```text
Joshua checkout ready at ~/Documents/GitHub/Joshua-AI-Robotics
Verified 3 user-level skill links for each of Codex and Claude Code.

Open your project in Codex or Claude Code and ask
“I plugged in my robotic arm. Can you help me get it working?”
```

The count comes from the checkout. Only a session in the client can confirm discovery. If discovery fails, print the absolute path to `docs/skills/joshua-onboarding/SKILL.md` and suggest asking the assistant to read it. Respect the client's workspace access controls.

### What happens after the first prompt

The onboarding skill uses the goal already stated. If the goal is unclear, it asks one question about what the user wants to do. Reading skills, explaining presets and drafting edits require no host checks, Docker, ROS or MCP. For example, a Windows user can inspect a simulation preset and a macOS user can draft a driver. Check prerequisites only for the requested operation. If the host cannot run it, explain the requirement and continue helping with the files.

| User goal | First action | When additional setup is needed |
|---|---|---|
| Understand Joshua or inspect hardware support | Read repository guides, factory code and catalog evidence. | No Docker for reading. Distinguish software support from physical test evidence. |
| Set up or run attached hardware | Match the device and task to an existing driver and preset. Offer guided registration if needed. | Validate the configuration offline before any authorized physical checks. |
| Edit a preset or add a driver | Route to guided integration and inspect existing implementations. | Use Docker and Bazel for compiled inspection, validation, builds and tests. Report any checks left unrun. |
| Try simulation | Inspect the complete preset for physical endpoints and explain the selected environment. | Prepare Docker and workload-specific dependencies before execution. |
| Observe a running robot | Check whether the client can already reach the requested runtime. | Offer local MCP activation only when needed. Camera access requires separate opt-in. |

### From a plugged-in device to a working configuration

> I plugged in my robotic arm. Can you help me get it working?

Start with the model and task the user supplied. For attached hardware, use available OS metadata without opening devices. Check model aliases, existing drivers, presets and catalog history. Ask only for missing facts that affect the next step. For example, the [SO-100 preset](config/config_preset/so100/teleoperate.pbtxt) uses the same servo IDs on both buses. If the roles are unclear, ask which bus is the leader before assigning them. A missing catalog entry alone does not rule out an existing driver.

**When a driver fits**, reuse the closest preset and draft the configuration in the user's project. If the model is missing from the catalog, offer optional registration. Users can still use the driver without registering the model.

**Validate the user's configuration.** The default [Compose setup](docker-compose.yml) mounts the Joshua checkout. For a preset in another project, mount the selected file read-only into the validation container and pass its container path to `joshua_validate_config`. Report the source path and result. If validation fails or cannot run, keep the draft, explain the next step and stop before hardware access. Revalidate after edits.

**When support is missing**, offer a walkthrough before making changes.

> I couldn't find a matching driver for this model. Would you like me to walk you through registering it with Joshua?

If the user accepts, follow [guided integration](docs/skills/joshua-guided-integration/SKILL.md). Use a contributor checkout (§3) for repository edits. If none is available, explain how to prepare one and continue planning without modifying the shared installation.

1. Confirm the model and revision against manufacturer documentation. Check available SDKs and reuse existing components wherever possible.
2. Create or update the [device record](docs/hardware_catalog/AGENTS.md). A candidate can be recorded before a driver exists. If the user wants to add support, implement the missing pieces, link the driver and preset, and run the relevant catalog, configuration and software tests.
3. Offer to walk through physical verification separately. Record the actual setup, outcomes, failures and limitations. Keep unperformed checks explicit and validation history limited to real runs.
4. Offer to contribute the record and any integration together in a PR. Publish only on request.

Registration grants no hardware access. Before an active probe or physical run, explain its effects and follow the [hardware rules](AGENTS.md#hardware-safety--read-this-first). Require a current request and confirmation that the hardware is set up. Even [opening a serial port](docs/JOSHUA_WIRE_VALIDATION.md#safety-and-scope) can reset a board. Firmware flashing remains a separate, human-initiated step.

## 2. Design decisions and trade-offs

| Proposed decision | Why | Cost or limitation |
|---|---|---|
| Use a small repository-owned Bash installer. | One copyable command can check prerequisites, reuse a checkout and explain the next step. | A plain clone is simpler. A remote shell script adds a trust boundary. Keep the clone path fully functional. |
| Give new users a depth-one clone of the planned `master` branch. | Skills, presets and code stay together. Skipping earlier history reduces the initial transfer. | The current files still take space. The tip of `master` can change between installs, and history-based tools may need a full clone. Moving the checkout can invalidate MCP registration. |
| Share one installation through user-level skill links and optional user-level MCP registration. | Users can switch projects or assistants without repeating setup. Both clients use the same code and skills. | Changes affect every project that uses Joshua. Moving the installation requires repairing its links and registrations. |
| Check automatically on use. Update code and skills together through Git on request. | A change to a workflow can ship with the code it describes. | Users must apply updates between sessions. A scheduled updater would reach idle installs but adds a background service. Defer plugins to keep distribution and versioning in Git. |
| Defer Docker, GPU tooling and MCP preparation. | Users exploring the project avoid a large download and host changes. | The first build or observation request takes longer. Show prerequisites and progress at that point. |
| Keep MCP local and read-only over stdio. | Reuse the existing server, native client registration and operator-controlled data source. | A successful connection alone says nothing about runtime freshness. Remote access and a background daemon are outside this proposal. |

**Future interoperability.** Joshua aims to be compatible with the Model Hardware Standard (MHS) as it matures. This proposal leaves the integration approach open.

A published Python CLI via `uvx` or an npm CLI via `npx` would provide package distribution and version selection. Both introduce another tool prerequisite and release workflow. Reconsider packaging if updates and removal outgrow the shell wrapper.

## 3. Checkout and update behavior

**Destination.** Use `~/Documents/GitHub/Joshua-AI-Robotics` as the default local folder. The Git remote is [`joshuarobotics/Joshua`](https://github.com/joshuarobotics/Joshua).

**Find the installation before cloning.** Keep one installation record per OS user on this machine with the canonical path and whether the installer manages updates. Serialize setup across clients. Apply the same lookup during onboarding, updates and MCP activation.

1. Reuse the recorded path after verifying it. A different working directory, source clone or requested destination cannot supersede an existing installation.
2. When no record exists, check existing Joshua skill links and MCP registrations for a common verified root. Reuse it if they agree. Conflicting roots require explicit repair before setup changes anything.
3. On first setup only, use an explicit destination if provided. Otherwise check the default path, then the legacy `~/Joshua` location. Reuse a verified checkout in place. If no checkout exists, clone once at the selected destination. Do not scan the home directory.
4. Record the verified path before linking clients so interrupted setup can resume. Reruns can add support for a newly detected assistant. Preserve unrelated settings and disclose which clients are configured.

**Proposed recovery behavior.** If a recorded path is missing, a registration points elsewhere or the requested destination conflicts, show the paths and stop before cloning or overwriting anything. Let the user explicitly confirm a verified replacement path. Repair only Joshua-owned entries, preserve prior MCP opt-in choices and verify all targets. If no copy remains, offer an explicit reinstall at the recorded location.

Verify the GitHub host, owner and repository for both SSH and HTTPS origins. For a checkout using the former organization name, confirm it still resolves to the same GitHub repository before reuse. Leave its remote unchanged. A matching folder name alone is insufficient.

**New checkout.** Publish the shortcut once `master` exists and includes the onboarding skills. Clone `https://github.com/joshuarobotics/Joshua.git` into a temporary sibling directory with `git clone --depth 1 --single-branch --branch master`. If `master` is unavailable, stop and explain how to retry. Verify the branch and canonical skill files before moving the checkout into place. Never overwrite an existing directory. Print the resolved commit SHA and remove only temporary files created by this invocation.

**Contributor path.** Source clones and worktrees are independent development files. Opening one must never create or switch the user installation. Offer a regular full-history clone of `develop` alongside the shortcut. An existing shallow clone can fetch missing history with `git fetch --unshallow`. A single-branch clone also needs the target branch fetched explicitly for branch comparisons. Never deepen an existing checkout automatically.

**Existing checkout.** Check for the expected project files. Preserve the current branch, worktree and local changes. Never pull, reset, stash or change remotes during onboarding. If the destination is unrelated, ambiguous or incomplete, stop with a recovery instruction. If an older checkout lacks a required skill, report what is missing and how to update it. Do not silently upgrade it.

### Check automatically, update on request

**Check on use.** Only installer-created checkouts qualify for managed updates. Record the installed SHA in local Git metadata. For a managed installation, installer reruns, the onboarding skill when invoked and local MCP startup share one check for `master`. Opening a folder alone does not run the skill. No daemon or scheduled job is required. Contributors keep their normal Git workflow.

- Query the verified origin with `git ls-remote --exit-code origin refs/heads/master`. Cache the successful result and timestamp per checkout and origin for 24 hours in Git metadata. Serialize concurrent checks. Compare the cached remote SHA with the current local `HEAD` each time.
- Keep the network request off the MCP startup path. Use a short timeout, disable credential prompts and back off after failures. If offline or the branch is missing, continue locally and report freshness as unknown. A failed check must never count as a successful refresh.
- If the SHAs differ, show the update command in onboarding or installer output. A difference alone cannot establish which revision is newer. MCP can record the result for the next notice without printing to protocol stdout. Never change tracked files or restart a running session during a check.

**Apply between sessions.** From the checkout root, the proposed command is `./scripts/joshua-update.sh`. It bypasses the cache, verifies the origin and fetches the current `master` tip. Only fast-forward a clean, installer-managed `master` that still points at the last installed commit. Stop with guidance for local edits, other branches, linked worktrees, divergent history or uncertain ancestry. Never reset or stash user work.

Validate the candidate’s canonical skill files before switching. On success, reconcile Joshua-owned user links for added, removed or renamed skills, record the previous and new SHAs, refresh the cached result and tell the user to reopen the assistant to load the new instructions. On failure, identify the last working revision and explain recovery at the registered path. Leave MCP preparation until the next observation request (§5).

**Removal.** Disconnect Joshua from clients that opted in. Remove only verified Joshua-owned links and the installation record. Leave checkout deletion to the user.

**Installer download.** The subshell holds the script in memory until curl finishes. It follows HTTPS redirects only and runs the installer only if curl succeeds and the script is nonempty. Serve the script with a `Content-Length` header so curl can detect a short transfer. Keep the script small enough to pass as a single argument to `bash -c`. It has no local script path, so resolve files from the verified checkout.

**Trust boundary.** The shortcut trusts the website. A successful download and a recorded checkout SHA do not authenticate the script. Publish an inspectable, versioned installer and a separate verification path for users who want to check its provenance before execution. For example, publish an [artifact attestation](https://cli.github.com/manual/gh_attestation_verify) and document the expected repository and build workflow. Never request `sudo`, install missing system packages or change shell startup files during onboarding.

## 4. Skill discovery and compatibility

Each skill lives in `docs/skills/<name>/SKILL.md` under the shared installation. Adapt the existing [skill installer](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/scripts/install-skills.sh#L126-L159) where supported. Detect clients without a picker. Create user-level directory links for `joshua-onboarding`, `joshua-guided-integration` and `joshua-add-subsystem-doc`.

| Client | Example user-level link | Target under the shared installation |
|---|---|---|
| Codex | `~/.agents/skills/joshua-onboarding` | `docs/skills/joshua-onboarding` |
| Claude Code | `~/.claude/skills/joshua-onboarding` | `docs/skills/joshua-onboarding` |

Use the [documented Codex user directory](https://developers.openai.com/codex/skills/) for new installs. Joshua's current `--target codex` writes under `$CODEX_HOME/skills` (default `~/.codex/skills`). Check both locations before writing. Reuse a working existing link to this installation. If a legacy link needs migration, explain the change and confirm it first. Avoid duplicate entries and leave unrelated skills intact.

Resolve Joshua reference files relative to the installation. Resolve the user's project files relative to their workspace. Never install a second copy in that workspace. Check that each link resolves to the intended skill directory. Report conflicts and leave personal files, foreign links and unrelated clients untouched. Never pass `--force` automatically.

If links or the helper are unavailable, provide direct paths to the Markdown files. No administrator rights, OS changes or Docker setup are required for reading. Report automatic discovery only after verifying it in the client.

## 5. Local MCP server and runtime attachment

[PR #203](https://github.com/joshuarobotics/Joshua/pull/203) separated development guidance from passive observation. The server source already ships in Joshua. **The user's host machine runs the MCP server.** The website distributes the installer. No Joshua cloud service, remote Docker daemon, inbound network port or always-on background service is required.

When the user opts in, check the [local MCP host requirements](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/docs/MCP_SETUP.md#L37-L40). The current local MCP setup path requires Ubuntu 22.04 or 24.04 on x86-64, Python 3, Docker Engine and Compose v2 or later. Build and simulation tasks retain their own documented prerequisites.

The AI client on that host starts `scripts/joshua_mcp.sh serve` as a local subprocess. The current launcher runs the prepared server in a local Docker container and carries MCP messages over the subprocess’s standard input and output (stdio). The client owns the connection lifetime. The robot runtime has a separate lifecycle and is unaffected by a client disconnect.

Each opted-in client registers `joshua` at user scope with the absolute launcher path from the same installation. Each may start its own subprocess. Other MCP servers, including NVIDIA integrations, remain independently configured. Joshua never installs or replaces them.

| Stage | Current behavior | Proposed behavior |
|---|---|---|
| Prepare | `joshua_mcp.sh doctor` checks readiness. `setup` can prepare Docker artifacts and check the protocol. | Explain cost and request consent before setup. Reuse a working generation. |
| Register | Setup registers Codex or Claude Code at user scope and also invokes the global skill installer. | Keep skills in onboarding. Reuse an enabled, matching registration. Check the effective server in the invoking project before connecting (§5.1). Ask for a client only if it cannot be identified. |
| Attach | Packaged setup reports `not_attached`. The standalone server accepts a snapshot directory. | Check access from the packaged reader before saving an attachment. Mount only the operator-selected snapshot directory read-only (§5.2). |
| Verify | Without snapshots, `get_runtime_status` can return `UNAVAILABLE` after a successful handshake. | Report registration, protocol, source identity, snapshot age and monitoring phase separately (§5.3). |
| Refresh | Source or image changes can require preparation and reconnection. | On the next observation request, offer a refresh if artifacts are stale. Preserve the working generation on failure. |

### 5.1 Verify the server in the user's project

Pass the invoking workspace separately from the Joshua installation root. A user-level entry can be correct in the installation and overridden in the user's project. Before registering or reporting a connection, on first use in each workspace, and after configuration changes, resolve the active client's effective `joshua` entry there. Compare its enabled state, stdio transport, absolute launcher, arguments and environment with the [expected registration](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/scripts/mcp_setup.py#L17-L39). Include project and managed settings in that check.

If a different server wins, the entry is disabled or the effective target cannot be verified, skip the tool call. Identify the workspace and configuration scope when available. Preserve the override and offer client-specific guidance. Recheck after resolution. Keep file-based skills available throughout.

### 5.2 Check snapshot access before attachment

The [default Compose runtime](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/tools/mcp/AGENTS.md#L224-L240) runs as root. The [packaged reader](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/scripts/mcp_runtime.py#L406) normally runs as the invoking user. A read-only mount alone cannot resolve an ownership mismatch.

Before persisting the selection, test the proposed mount under the reader's actual identity and namespace. Require a private directory and, when present, a private snapshot file owned by the reader's effective UID as visible in the container. Keep the directory pinned and retain the [reader's file, boot and clock checks](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/tools/mcp/snapshot_observer.py#L292-L377) at attachment and read time. If the host cannot supply the required clock identity, explain the unsupported setup. For a mismatch, explain how the operator can configure matching identities. Preserve the previous attachment, never widen permissions or elevate the reader, and never substitute the previous source for the requested one.

The launcher writes snapshots with `--observation_dir`. The standalone reader uses `--observation-dir` for the same directory. If the running process has no configured snapshot source, explain the prerequisite and stop. Never start or restart a robot to satisfy observation. Current snapshot observation excludes simulation. Camera images remain a separate permission and configuration path.

### 5.3 Distinguish recent data from a running system

Bind an authorized attachment to the selected source and runtime `instance_id`. If the expected instance cannot be established, report identity as unverified. Never silently follow a new instance after a restart. A successful read (`status_code=OK`) and a recent snapshot (`availability=fresh`) describe the data. The launcher also [publishes a final snapshot](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/launcher/node_manager/node_manager.cc#L883-L927). Report `data.phase` with the snapshot age.

- `monitoring` means the last publication occurred during monitoring. It cannot establish current readiness or physical state.
- `shutdown_requested` means shutdown was requested. `monitor_finished` means monitoring ended. Neither qualifies as live, even at one second old.
- Label stale data as historical. If the snapshot is missing, invalid, from another instance or has an unknown phase, report that current state cannot be confirmed.

## 6. Rollout and acceptance criteria

1. **Repository first.** Move goal selection ahead of Docker in the onboarding skill. Test both clients from a separate user project after a single installation. Confirm a real first prompt works without Docker or an MCP connection.
2. **Installer and website.** Test both checkout commands in their intended shells before publication. Verify skills-only onboarding on Linux, macOS and Windows with Docker absent. Replace the website’s conflicting native-install guidance with a link to the supported development guide. Keep direct cloning available if the installer is withdrawn.
3. **Optional MCP improvements.** Test registration and read-only attachment with fixtures. Ship independently of the first-use flow. Keep the existing standalone observation procedure available during rollout.

| Release check | Expected result |
|---|---|
| **AX** · Ask each assistant “Can Joshua work with an SO-100?” with Docker absent, MCP disconnected and no hardware | Each assistant identifies the matching preset, distinguishes software support from physical verification and suggests a next step without device access or host changes. |
| **DX** · Add a test model that reuses an existing driver in a contributor checkout | A developer follows the integration guide, validates the record and preset, and confirms both assistants find the same configuration in that checkout without client-specific edits. |
| **UX** · Start with the prerequisites, one or both supported clients and no Docker | A new user runs one command and gets a useful answer in their own project. No assistant picker, manual configuration or second setup command. Every installed supported client discovers the shared skills. Installation writes no project files. |
| No supported client detected | Report the checkout path and how to read the onboarding instructions directly. Do not report successful client registration. |
| No Bash or curl | The Git command gets the skills in one step without running the installer. |
| Unlisted model with a compatible driver | Reuse the driver and offer optional catalog registration. No new driver or hardware access is required to draft the configuration. |
| Ambiguous leader and follower buses | Ask for the missing mapping without opening either port or assuming roles from port order. |
| No matching driver, walkthrough declined | Explain the gap and stop without creating files or contacting hardware. |
| Project preset and bundled example share a filename | An invalid project preset fails validation even when the example passes. An unavailable mount leaves the draft unverified. Neither case permits device access. |
| Registration accepted, no contributor checkout available | Offer the contributor setup and continue planning. No automatic clone or changes to the shared installation. |
| Registration accepted, no physical test performed | Validate the candidate record in a contributor checkout. Leave physical test history empty for a new model, preserve the shared installation and publish nothing. |
| Symlinks unavailable | All three canonical files remain readable. An explicit first prompt works without host setup or privileged changes. |
| Host outside local MCP support | Skill guidance works. A request for local MCP explains the host requirement without blocking further skill use. |
| Fresh clone of `master` with working links | `git rev-parse --is-shallow-repository` returns `true`, the current branch is `master`, the printed SHA matches `HEAD`, and all installed user skill links resolve to that checkout. |
| Repeat setup from another project or simultaneous setup in two clients | One recorded installation, no duplicate clone, no changes to existing branches, worktrees or local edits. |
| Missing recorded path or conflicting registrations | Display the conflict without creating a second installation. Confirm repair before changing any paths. |
| Existing unrelated MCP servers | Activating Joshua preserves all other server entries. Each opted-in client uses the same Joshua launcher. |
| HTTP error, redirect to HTTP, short transfer or empty download | Exit with a nonzero status without running the installer. |
| Successful download, direct or via HTTPS redirect | Run the installer once and return its exit status, including failures. |
| Missing Git, missing `master` or occupied destination | A specific recovery message, no false success and no lost user files. |
| Onboarding and MCP start concurrently | One remote check per 24-hour window after success. The MCP handshake completes without waiting for Git. |
| Offline or missing remote branch on repeat use | Existing checkout remains usable. Freshness is unknown and the previous success timestamp is unchanged. |
| Remote advances while an assistant is open | Detection leaves files untouched. An explicit update between sessions fast-forwards an eligible checkout. |
| Explicit update on a modified, divergent or contributor checkout | No branch or worktree changes. The user receives a specific explanation. |
| New, renamed or removed skill | After reopening, the canonical files and any supported discovery paths reflect the updated skill set without Docker. |
| Existing Codex skill in the legacy directory | One discoverable skill per name after a rerun. No duplicate user links or unapproved replacements. |
| Installation A is valid but workspace B overrides `joshua` | Block observation in B without invoking either server or modifying the override. Verify the matching case in a clean workspace. |
| Private snapshots with matching and mismatched UIDs | A matching reader can read a valid fixture. A nonroot reader rejects a root-owned `0700` directory or wrong-owner file and preserves prior settings. |
| One-second-old snapshots for all three phases | Age stays fresh. The final two phases report shutdown requested or monitoring ended. A different instance is never reported as the selected runtime. |
| MCP unavailable, stale, fresh or denied | Each condition is distinguishable. No implicit camera access, hardware launch or host modification. |

For a first-user pilot, record time from copying the command to the first useful answer, completion without help, and failure stage. Measure the first live observation separately. Collect timings only with permission. Establish a baseline before setting time targets.

## References

The implementation baseline is [Joshua at 8ee6565d](https://github.com/joshuarobotics/Joshua/tree/8ee6565d3ef0f486b08d0439440d996792daa81c). This document proposes changes for review. The linked operating guides remain authoritative for current behavior.

- [Getting started](https://github.com/joshuarobotics/Joshua/blob/develop/docs/GETTING_STARTED.md) and [hardware safety](https://github.com/joshuarobotics/Joshua/blob/develop/AGENTS.md#hardware-safety--read-this-first)
- [Onboarding workflow](https://github.com/joshuarobotics/Joshua/blob/develop/docs/skills/joshua-onboarding/SKILL.md) and [repository skills](https://github.com/joshuarobotics/Joshua/blob/develop/docs/skills/AGENTS.md)
- [MCP setup and recovery](https://github.com/joshuarobotics/Joshua/blob/develop/docs/MCP_SETUP.md), [registration implementation](https://github.com/joshuarobotics/Joshua/blob/8ee6565d3ef0f486b08d0439440d996792daa81c/scripts/mcp_setup.py#L356-L412) and [snapshot contract](https://github.com/joshuarobotics/Joshua/blob/develop/tools/mcp/AGENTS.md#optional-runtime-observations)
- [Website entry point](https://github.com/joshuarobotics/Joshua-AI-Robotics.github.io/blob/main/index.html#L63-L72) and [existing website setup guide](https://github.com/joshuarobotics/Joshua-AI-Robotics.github.io/blob/main/docs/getting-started.html#L125-L142)
- Client discovery rules for [Codex](https://developers.openai.com/codex/skills/) and [Claude Code](https://code.claude.com/docs/en/skills)
