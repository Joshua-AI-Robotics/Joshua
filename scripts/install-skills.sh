#!/usr/bin/env bash
# Install repo-owned skills (docs/skills/joshua-*) into local AI coding agents,
# such as Codex, Claude Code, Gemini/Antigravity, and ~/.agents, so they can be
# invoked.
#
# docs/skills/ is the single source of truth. A skill placed there is NOT
# discoverable on its own — each agent reads skills from its own directory
# (Codex $CODEX_HOME/skills, Claude Code ~/.claude/skills, Gemini/Antigravity
# ~/.gemini/config/skills, generic ~/.agents/skills). This script symlinks every
# docs/skills/joshua-* into those directories. Run it once per environment (and
# again after adding a skill). See docs/skills/AGENTS.md.
#
# The link points back at the repo, so editing a skill in docs/skills/ updates
# what every agent sees — the repo stays the source of truth. This script never
# writes into docs/skills/. Symlinks only: Joshua development is Ubuntu-only, so
# symlinks are always available; a copy mode would drift from the source and is
# deliberately not offered.
#
# Usage:
#   scripts/install-skills.sh                      # symlink into detected agent skill dirs
#   scripts/install-skills.sh --target <name|all>  # explicitly target codex|claude|gemini|agents|all
#   scripts/install-skills.sh --dry-run            # print what would happen, change nothing
#   scripts/install-skills.sh --force              # replace a real (non-symlink) dest
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/docs/skills"

DRY_RUN=0
FORCE=0
REQUESTED_TARGETS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --force)   FORCE=1; shift ;;
    --target)
      [[ $# -ge 2 ]] || { echo "--target requires a value: codex|claude|gemini|agents|all" >&2; exit 2; }
      REQUESTED_TARGETS+=("$2")
      shift 2 ;;
    --target=*)
      REQUESTED_TARGETS+=("${1#--target=}")
      shift ;;
    -h|--help)
      sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    *)
      echo "unknown argument: $1" >&2
      exit 2 ;;
  esac
done

if [[ ! -d "$SRC" ]]; then
  echo "no $SRC/ — nothing to install" >&2
  exit 0
fi

# Candidate agent skill directories. By default a directory is used only if its
# parent already exists, so we never create a skill dir for an agent that is not
# installed. Passing --target <name|all> explicitly creates the selected dir(s).
codex_skill_home="${CODEX_HOME:-$HOME/.codex}"
declare -A TARGET_MAP=(
  [codex]="$codex_skill_home/skills"
  [claude]="$HOME/.claude/skills"
  [gemini]="$HOME/.gemini/config/skills"
  [agents]="$HOME/.agents/skills"
)
ALL_TARGET_NAMES=(codex claude gemini agents)

EXPLICIT_MODE=0
SELECTED_NAMES=()
if [[ ${#REQUESTED_TARGETS[@]} -gt 0 ]]; then
  EXPLICIT_MODE=1
  select_all=0
  declare -A SEEN_TARGETS=()
  for req in "${REQUESTED_TARGETS[@]}"; do
    if [[ "$req" == "all" ]]; then
      select_all=1
    elif [[ -n "${TARGET_MAP[$req]+x}" ]]; then
      if [[ -z "${SEEN_TARGETS[$req]+x}" ]]; then
        SEEN_TARGETS[$req]=1
        SELECTED_NAMES+=("$req")
      fi
    else
      echo "unknown target: $req (expected codex|claude|gemini|agents|all)" >&2
      exit 2
    fi
  done
  if [[ $select_all -eq 1 ]]; then
    SELECTED_NAMES=("${ALL_TARGET_NAMES[@]}")
  fi
else
  SELECTED_NAMES=("${ALL_TARGET_NAMES[@]}")
fi

# Collect the skills to install: docs/skills/joshua-* that contain a SKILL.md.
# An empty list is not an early exit — prune_stale below still needs to run so
# that removing the last skill cleans up its leftover link.
mapfile -t SKILLS < <(find "$SRC" -mindepth 1 -maxdepth 1 -type d -name 'joshua-*' | sort)

# Remove links this script previously created that no longer have a source —
# e.g. a skill renamed or deleted in the repo. Only touches symlinks under the
# target that point back into our source tree, never real files or foreign
# links, so a stale broken link can't crash an agent's skill loader.
prune_stale() {
  local target_dir="$1" link name src
  [[ -d "$target_dir" ]] || return 0
  while IFS= read -r link; do
    [[ -z "$link" ]] && continue
    src="$(readlink "$link")"
    case "$src" in
      "$SRC"/*) ;;                      # only our own links
      *) continue ;;
    esac
    name="$(basename "$link")"
    if [[ ! -d "$SRC/$name" ]]; then
      if [[ $DRY_RUN -eq 1 ]]; then
        echo "would prune stale: $link -> $src"
      else
        rm -f "$link"
        echo "pruned stale: $link"
      fi
    fi
  done < <(find "$target_dir" -mindepth 1 -maxdepth 1 -type l -name 'joshua-*')
}

link_one() {
  local skill_dir="$1" target_dir="$2"
  local name dest
  name="$(basename "$skill_dir")"
  dest="$target_dir/$name"

  # Only refresh a link we own (one already pointing under $SRC). A real
  # directory, or a symlink to something else (a local experiment, another
  # checkout), is left alone unless --force — we never silently clobber it.
  if [[ -L "$dest" ]]; then
    local cur; cur="$(readlink "$dest")"
    case "$cur" in
      "$SRC"/*) ;;                    # our own link — safe to refresh
      *)
        if [[ $FORCE -eq 0 ]]; then
          echo "skip: $dest is a symlink to $cur (not ours) — pass --force to replace" >&2
          return
        fi ;;
    esac
  elif [[ -e "$dest" && $FORCE -eq 0 ]]; then
    echo "skip: $dest exists and is not a symlink — pass --force to overwrite" >&2
    return
  fi

  if [[ $DRY_RUN -eq 1 ]]; then
    echo "would symlink: $dest -> $skill_dir"
    return
  fi

  mkdir -p "$target_dir"
  rm -rf "$dest"
  ln -s "$skill_dir" "$dest"
  echo "symlink: $dest -> $skill_dir"
}

installed_any=0
for name in "${SELECTED_NAMES[@]}"; do
  target="${TARGET_MAP[$name]}"
  parent="$(dirname "$target")"
  if [[ $EXPLICIT_MODE -eq 0 && ! -d "$parent" ]]; then
    echo "skip ($name): $parent not present (pass --target $name to create)"
    continue
  fi
  installed_any=1
  prune_stale "$target"
  for skill in "${SKILLS[@]}"; do
    [[ -f "$skill/SKILL.md" ]] || continue
    link_one "$skill" "$target"
  done
done

if [[ ${#SKILLS[@]} -eq 0 ]]; then
  echo "no joshua-* skills in $SRC/ — pruned any stale links, nothing to install"
fi

if [[ $installed_any -eq 0 ]]; then
  echo "" >&2
  echo "No agent skill directories detected. Skills remain in $SRC/;" >&2
  echo "pass --target <codex|claude|gemini|agents|all> to create them explicitly," >&2
  echo "or ask your assistant to read docs/skills/joshua-onboarding/SKILL.md directly." >&2
fi
