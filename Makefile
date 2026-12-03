# Developer entry points. `make check` runs what CI runs, so a green local run
# means a green pipeline. It works without Python 3.14 on the host as long as
# Docker is installed: see tools/check.sh.

.PHONY: help setup check guard history icon hassfest

help:
	@echo "setup     link the git hooks (pre-commit, commit-msg)"
	@echo "check     guard, ruff and pytest (uses a throwaway container if needed)"
	@echo "guard     leak check over the working tree, and the guard's own tests"
	@echo "history   leak check over every commit on every branch"
	@echo "hassfest  Home Assistant's manifest validator, in its own container"
	@echo "icon      regenerate the brand icons"

setup:
	ln -sf ../../hooks/pre-commit .git/hooks/pre-commit
	ln -sf ../../hooks/commit-msg .git/hooks/commit-msg
	@echo "hooks linked. run 'make check' before pushing."

check:
	bash tools/check.sh

guard:
	bash tools/leak-check.sh
	bash tools/test-guard.sh

history:
	bash tools/leak-check.sh --history

hassfest:
	docker run --rm --name e2e-haflowq-hassfest -v "$(CURDIR)":/github/workspace ghcr.io/home-assistant/hassfest

icon:
	python3 tools/make-icon.py
