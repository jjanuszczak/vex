# F01 Repository and CI

Build a Python project that a developer or agent can install from a clean checkout and use to run fixture tests. The first four packages can start independently. F01 provides the shared installation and test commands for integration.

## Ownership

Own `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore`, `.github/workflows/ci.yml`, `src/vex/__init__.py`, and `tests/test_bootstrap.py`. Add a short development setup section to [README.md](../../README.md). F02 and F03 own their contract packages and fixture directories. F04 owns provider documentation.

Use an existing Git repository if one is available. If the work starts from a plain directory, initialize Git locally as part of the scaffold. Remote creation, publication and branch rules depend on the team's repository setup.

## Build steps

1. Configure project name `vex`, Python 3.12 as the initial development and CI baseline, and package discovery under `src/`. Use the `uv` project workflow, a standard build backend such as Hatchling, and a committed lockfile. Include Pydantic v2 and PyYAML for the contract packages, and pytest and Ruff as development dependencies. Configure Ruff for Python 3.12 with a minimal lint rule set. [uv locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/)
2. Add a package import smoke test that installs and imports `vex` through the normal package path. Configure pytest to discover the full `tests/` directory, so merging F02 and F03 adds their tests automatically.
3. Ignore environment files, virtual environments, bytecode and caches, local vault and connection state, and generated LanceDB directories. Keep synthetic fixtures and the existing planning artifacts trackable. Avoid blanket ignores for Markdown, YAML, JSON or spreadsheets.
4. Add a GitHub Actions workflow for pushes and pull requests, with read-only repository permissions. Install the declared Python and uv versions, then run the checks below. Test on Linux and macOS. Fixture tests use no provider credentials, model downloads or external service access. Dependency setup can access the package index.
5. Document the exact setup and test commands in the README. Note that the CLI package is implemented later in L04. Keep this scaffold focused on installation, packaging and tests.

## Verification

Run these commands from a clean checkout after installation of Python and uv:

```sh
uv lock --check
uv sync --locked --all-groups
uv run --locked ruff check src tests
uv run --locked pytest
uv build
```

Show that the smoke test passes in a clean environment and that the installed package imports from the repository's `src/vex/`. Record the Linux and macOS CI results if the repo remote is available. If CI cannot be run, attach the local command results and identify which runner still needs verification.

## Handoff

F02 and F03 should add tests under their assigned paths without editing the workflow or manifest. If either package needs an additional dependency, coordinate a standalone manifest and lockfile change with the F01 owner. Give downstream agents the exact command for running the full suite and a single test file.

## Implementation evidence (2026-12-26)

- The shared scaffold is complete: Python 3.12 baseline, committed lockfile, Hatchling build, Ruff configuration, `.gitignore`, the bootstrap import smoke test, and the GitHub Actions matrix on `ubuntu-latest` and `macos-latest` with read-only permissions, pinned Python from `.python-version`, and pinned uv. No fixture test needs provider credentials, model downloads or external services.
- The CI matrix blocker is resolved. The December 17 and 20 runs failed because the credential-free installed poll CLI test resolved `gwscli` through `shutil.which`, which is absent on CI runners; the lookup is patched to the pinned absolute path. CI run 51898800009 on commit 63d8da3 passed on both runners (lock check, locked sync, Ruff, full pytest, build).
- Local verification on 2026-12-26: `uv lock --check`, `uv sync --locked --all-groups`, Ruff, the full suite (182 tests) and `uv build` pass; the full suite also passes with a runner-equivalent PATH that has no `gwscli`, confirming no test depends on the local binary.
- The README documents the exact setup and verification commands, and the package map links the CI workflow. F01 is accepted; dependent packages keep their own acceptance gates.
