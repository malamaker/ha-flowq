# Contributing

## Setup

```sh
make setup    # links hooks/pre-commit and hooks/commit-msg into .git/hooks
make check    # everything CI runs
```

`make check` runs the leak guard and its self-test on your machine, then ruff
and pytest. The tests use `pytest-homeassistant-custom-component`, which needs
**Python 3.14 or newer**.

- With Python 3.14 installed, `make check` creates `.venv` and runs there.
- Without it, but with Docker installed, `make check` runs lint and tests in a
  throwaway `python:3.14-slim` container that removes itself on exit. Nothing
  is installed on your machine; the virtual environment lives in `.venv`
  inside the repository (git-ignored) so the next run reuses it. The first run
  downloads Home Assistant and takes several minutes.
- With neither, `make check` stops and says which version it needs.

`make hassfest` runs Home Assistant's manifest validator in its own container.
Its image is published for x86-64 only, so on an ARM machine (a Raspberry Pi,
Apple silicon without emulation) it runs only in CI.
The HACS validation runs only on GitHub, because it inspects the repository
itself (description, topics, licence).

## Rules for changes

- **No farm-specific values.** No real printer serials, addresses, API keys or
  access codes, in code, tests, docs or commit messages. Test fixtures use
  serials containing `EXAMPLE`, documentation address ranges (`192.0.2.0/24`)
  and keys that do not look like a real FlowQ key. `tools/leak-check.sh`
  enforces this; `tools/test-guard.sh` proves it can fail. Its patterns are
  generic; to also block your own site's device names, address ranges or any
  other word, put `label|regex` lines in `tools/leak-check.local`, which git
  ignores. The tree scan, the history scan and the commit-msg hook all apply
  them.
- **No new runtime dependencies.** `requirements` in the manifest stays empty;
  the FlowQ client uses Home Assistant's own HTTP session.
- **One version.** Bump `version` in the manifest and the top CHANGELOG entry
  together.
- The Home Assistant version the tests run against is pinned through
  `pytest-homeassistant-custom-component` in `requirements_test.txt`. Move it on
  purpose, in its own change.
