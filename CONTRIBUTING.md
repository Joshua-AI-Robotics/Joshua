# Contributing to Joshua

The repository [AGENTS.md](AGENTS.md) is the authoritative contribution guide
for people and coding agents. Start with its [contribution workflow](AGENTS.md#contribution-workflow).

- [Development environment](AGENTS.md#development-environment)
- [Coding guidelines](AGENTS.md#coding-guidelines)
- [Tests](AGENTS.md#test) and [lint](AGENTS.md#lint) — run `./hooks/lint_check.sh` to check changed files.
  Use `--fix` to apply fixes, `--verbose` for details, or `--base REF` to compare against another branch.
  Run the lint regression tests with `docker compose run --rm lint python3 hooks/lint_check_test.py`.
- [Pull requests and review](AGENTS.md#pull-requests-and-review)
- [Contribution rights and licensing](AGENTS.md#contribution-rights-and-licensing)
- [Contributor copyright assignment workflow and inactive preview](docs/CONTRIBUTION_ASSIGNMENT.md)
- [Releases and versioning](AGENTS.md#releases-and-versioning) — run `python3 hooks/version_check.py` locally to check that `MODULE.bazel` matches `VERSION`, as CI does.
- [Hardware catalog contributions](docs/hardware_catalog/AGENTS.md#add-a-device-or-validation-run)
- [Hardware authorization](AGENTS.md#hardware-safety--read-this-first)

This file provides GitHub's contribution-guidelines entry point. Keep rules in
`AGENTS.md` rather than duplicating them here.
