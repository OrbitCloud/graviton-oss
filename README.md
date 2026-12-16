# Graviton CDK – "Infrastructure as Lego"

![Alt text](graviton.jpg)

![Build status](https://github.com/OrbitCloud/Graviton/actions/workflows/build.yml/badge.svg)
![License](https://img.shields.io/badge/License-MIT-green)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/charliermarsh/ruff/main/assets/badge/v2.json)](https://github.com/charliermarsh/ruff)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)

## Overview

Graviton CDK is a modular infrastructure as code (IaC) development kit that enables composing secure, reliable and manageable infrastructure stacks using reusable components akin to building Lego.

> :information_source: **Versioning**: Pinning a specific version of Graviton is recommended for downstream use. The project is under active development, so capturing and validating any breaking changes or unexpected updates before upgrading is the consumer's responsibility.

## Development

Dependencies are managed with [uv](https://docs.astral.sh/uv/): `pyproject.toml` declares
them and `uv.lock` pins every version. `make install` (`uv sync`) creates `.venv` with the
Python version from `.python-version`; run tools in it with `uv run <command>`.

```ansi
Usage: make <command>

Initialize dev environment
    install              Install dependencies with uv
    install-precommit    Install pre-commit hooks

Local development
    stacks               Check for changes in stacks
    test                 Run tests
    fmt                  Ruff formatter and linter (autofix)
    lint                 Ruff formatter and linter (check mode)
    pyright              Run Pyright type checker
    smoke                Build the wheel, install it in a clean venv and import every brick

Scaffolding
    component            Create a new component
    base                 Create a new base

Dependency chores
    outdated             Check for outdated direct dependencies
    update               Update uv.lock and pre-commit hooks

Help
    help                 (Default) Print listing of key targets with their descriptions
```

## Adding components & bases

- Structure based on [Polylith](https://polylith.gitbook.io/polylith/) & [python-polylith](https://github.com/DavidVujic/python-polylith).
- Every brick under `components/orbitcloud_graviton/` and `bases/orbitcloud_graviton/` is
  packaged in the wheel automatically.
- The Polylith CLI reads the bricks from `[tool.polylith.bricks]` in `pyproject.toml`. After
  creating a brick, run `poly sync` to add it there; the test suite fails until you do.

```bash
# Create a new component
make component

# Create a new base
make base

# Add new bricks to [tool.polylith.bricks] (python-polylith CLI)
uvx --from polylith-cli poly sync

# Workspace overview
uvx --from polylith-cli poly info
```

## Versioning & Commit messages

Releases are made by [Release Please](https://github.com/googleapis/release-please)
from the [Conventional Commits](https://www.conventionalcommits.org/) merged to `main`:

1. Merge PRs to `main` with conventional commit messages (squashing several commits
   uses the PR title, so give the PR a conventional title too).
2. The Release Please workflow keeps one release PR open, `chore(main): release X.Y.Z`.
   It bumps `VERSION` and the project version in `pyproject.toml` and `uv.lock`, and
   adds the release notes to `CHANGELOG.md`. It is rebuilt on top of `main` only when its release notes
   change, e.g. after a new `feat`, `fix`, `perf` or `refactor` commit, so other
   commits (such as Dependabot's `build(deps)` bumps) can leave it behind `main`.
   `main` requires PRs to be up to date: if the release PR is out of date, use
   "Update branch" (or wait for the next releasable commit) before merging.
3. Merge the release PR to release: Release Please tags `vX.Y.Z` and publishes the
   GitHub release, and the workflow adds an `X.Y.Z` tag on the same commit. Pin
   either tag (`tag = "X.Y.Z"` in a uv git source, `@vX.Y.Z` in a pip URL).

Don't edit `VERSION`, the project version in `pyproject.toml` or `uv.lock`,
`CHANGELOG.md` or `.release-please-manifest.json` by hand. The config is in `release-please-config.json`.

To communicate the intent of your changes to the release process, use these prefixes:

- `feat:` New feature - minor version bump
- `fix:` Bug fix - patch version bump
- `perf:` Performance improvement - patch version bump
- `refactor:` Code refactor - patch version bump
- `test:` Adding or updating tests
- `style:` Code style update
- `chore:` Maintenance task
- `build:` Build and dependency changes (e.g. bumping dependencies)
- `docs:` Documentation update
- `ci:` CI/CD related changes

`test`, `style`, `chore`, `build`, `docs` and `ci` commits don't start a release on
their own and are left out of the changelog.

Commit messages are checked by the commitizen `commit-msg` hook. Enable it with
`pre-commit install --hook-type commit-msg`; `cz commit` helps write a valid message.

### Breaking changes

Mark a breaking change with `!` after the type (`feat(az_sql)!: ...`) or a
`BREAKING CHANGE:` footer, which `cz commit` writes for you. Both go into the
changelog and release notes.

We're still in v0.x.x, and all versions are considered unstable: with
`bump-minor-pre-major` set in `release-please-config.json`, a breaking change bumps
the minor version, not the major one.
