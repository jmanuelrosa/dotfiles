.PHONY: deps lint lint-static prepush hooks syntax check check-role run run-role test verify harness harness-check harness-apply harness-report skill-drift vm-create vm-start vm-ssh vm-destroy

# Active profile. Override at the CLI: `make run PROFILE=work`.
PROFILE ?= personal

# The harness payload, and its generator. uv supplies a Python with tomllib whatever
# python3 is on PATH.
HARNESS ?= roles/ai/files/harness
HARNESS_BUILD = uv run --no-project python $(HARNESS)/bin/harness-build

# Rendered files name the main checkout's harness path, as bin/prepush and CI do, so a
# worktree renders and checks the same bytes the main checkout would.
HARNESS_MAIN := $(patsubst %/.git,%,$(shell git rev-parse --path-format=absolute --git-common-dir 2>/dev/null))
HARNESS_RENDER_ROOT ?= $(patsubst $(HOME)/%,~/%,$(HARNESS_MAIN)/$(HARNESS))
export HARNESS_RENDER_ROOT

# Test deps are resolved per-run by uv, so there is no venv to create or refresh.
PYTEST = uv run --with pytest --with pyyaml pytest

# Linters run pinned and uninstalled, so a new default rule upstream cannot turn CI red.
MARKDOWNLINT = bunx markdownlint-cli2@0.24.0
RUFF = uv run --quiet --no-project --with ruff==0.17.2 ruff
SHELLCHECK = uv run --quiet --no-project --with shellcheck-py==0.11.0.1 shellcheck

# Install / refresh pinned Ansible collections
deps:
	ansible-galaxy collection install -r requirements.yml

# Static analysis
lint: lint-static harness-check
	ansible-lint

# Every linter that needs no vault, so CI runs these. bin/lint-files picks each one's files
# by shebang, since the hooks are python behind a .sh name, and skips upstream catalog entries.
lint-static:
	$(MARKDOWNLINT) $$(bin/lint-files markdown)
	$(RUFF) check $$(bin/lint-files python)
	$(SHELLCHECK) $$(bin/lint-files shell)
	@for f in $$(bin/lint-files fish); do fish --no-execute "$$f" || exit 1; done
	fish_indent --check $$(bin/lint-files fish)

# Every check CI runs, in parallel, against the pinned agent catalog. The pre-push hook in
# .githooks calls this; run by hand it scans every commit no remote has yet for secrets.
prepush:
	@uv run --quiet --no-project --with pyyaml python bin/prepush

# git never activates a tracked hook on its own, so each clone runs this once.
hooks:
	git config core.hooksPath .githooks

# Every python suite: the tools, the registries, the skill scripts, the hook, and the
# suite layout itself. Fast, hermetic, no vault or become password.
#
# The roots are listed in pytest.ini rather than here, so `pytest` on its own collects
# what `make test` does. Naming one path here is what let four suites go dark.
#
# PYTHONDONTWRITEBYTECODE keeps pytest's assertion rewriter from leaving __pycache__
# inside a skill directory, which is symlinked whole into ~/.claude.
test:
	PYTHONDONTWRITEBYTECODE=1 $(PYTEST) -q

# Render every harness's permission and sandbox files from $(HARNESS)/policy. Writes
# Claude's settings.json only when an owned key changed, so close Claude sessions first.
harness:
	PYTHONDONTWRITEBYTECODE=1 $(HARNESS_BUILD) build

# Write nothing; name each file or owned key that no longer matches the policy.
harness-check:
	PYTHONDONTWRITEBYTECODE=1 $(HARNESS_BUILD) build --check

# Merge shared MCP servers into Claude's user config, or Codex's config and rules.
# Codex stays explicit; the ai role applies Claude during provisioning. CHECK=1 writes nothing.
TARGET ?= codex
harness-apply:
	PYTHONDONTWRITEBYTECODE=1 $(HARNESS_BUILD) apply $(TARGET) $(if $(CHECK),--check)

# Every policy rule a harness receives no counterpart for.
harness-report:
	PYTHONDONTWRITEBYTECODE=1 $(HARNESS_BUILD) report

# Upstream commits since each pinned skill SHA that touch a vendored skill. Read-only,
# but it calls the GitHub API through gh, so it needs a login and the network.
skill-drift:
	PYTHONDONTWRITEBYTECODE=1 roles/ai/files/scripts/skill-drift/skill-drift

syntax:
	ansible-playbook --syntax-check --inventory inventory.yml --extra-vars "profile=$(PROFILE)" dotfiles.yml

# Preview (dry-run, no changes applied)
check:
	ansible-playbook --check --diff --inventory inventory.yml --ask-vault-password --ask-become-pass --extra-vars "profile=$(PROFILE)" dotfiles.yml

check-role:
	@test -n "$(ROLE)" || (echo "Usage: make check-role ROLE=shell" && exit 1)
	ansible-playbook --check --diff --inventory inventory.yml --ask-vault-password --ask-become-pass --extra-vars "profile=$(PROFILE)" --tags $(ROLE) dotfiles.yml

# Execute
run:
	ansible-playbook --inventory inventory.yml --ask-vault-password --ask-become-pass --extra-vars "profile=$(PROFILE)" dotfiles.yml

run-role:
	@test -n "$(ROLE)" || (echo "Usage: make run-role ROLE=shell" && exit 1)
	ansible-playbook --inventory inventory.yml --ask-vault-password --ask-become-pass --extra-vars "profile=$(PROFILE)" --tags $(ROLE) dotfiles.yml

# Smoke-test that core tooling and config symlinks landed
verify:
	@echo "Verifying installed tooling..."
	@for cmd in bat eza fd glow rg tv fish starship gh git hostof lns shoo; do \
		if command -v $$cmd >/dev/null 2>&1; then \
			echo "  [ok]   $$cmd"; \
		else \
			echo "  [MISS] $$cmd" && exit 1; \
		fi; \
	done
	@if [ -f $$HOME/.local/bin/hostof ] && [ ! -L $$HOME/.local/bin/hostof ]; then \
		echo "  [ok]   $$HOME/.local/bin/hostof is a release asset"; \
	else \
		echo "  [MISS] $$HOME/.local/bin/hostof is not a release asset" && exit 1; \
	fi
	@if [ -f $$HOME/.local/bin/lns ] && [ ! -L $$HOME/.local/bin/lns ]; then \
		echo "  [ok]   $$HOME/.local/bin/lns is a release asset"; \
	else \
		echo "  [MISS] $$HOME/.local/bin/lns is not a release asset" && exit 1; \
	fi
	@if [ -f $$HOME/.local/bin/shoo ] && [ ! -L $$HOME/.local/bin/shoo ]; then \
		echo "  [ok]   $$HOME/.local/bin/shoo is a release asset"; \
	else \
		echo "  [MISS] $$HOME/.local/bin/shoo is not a release asset" && exit 1; \
	fi
	@echo "Verifying config symlinks..."
	@for link in \
		$$HOME/.config/bat/config \
		$$HOME/.config/ripgrep/config \
		$$HOME/.config/eza/theme.yml \
		$$HOME/.config/glow/glow.yml \
		$$HOME/.config/fish/config.fish \
		$$HOME/.config/starship.toml \
		$$HOME/.config/ghostty/config \
		$$HOME/.config/television/config.toml; do \
		if [ -L $$link ]; then \
			echo "  [ok]   $$link"; \
		else \
			echo "  [MISS] $$link" && exit 1; \
		fi; \
	done
	@echo "All checks passed."

# macOS VM testing (requires: brew install cirruslabs/cli/tart)
vm-create:
	tart clone ghcr.io/cirruslabs/macos-sequoia-base:latest dotfiles-test

vm-start:
	tart run dotfiles-test

vm-ssh:
	ssh admin@$$(tart ip dotfiles-test)

vm-destroy:
	tart delete dotfiles-test
