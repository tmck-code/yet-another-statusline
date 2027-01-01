hooks:
	@if [ "$$(git config --local --get core.hooksPath)" = ".github/hooks" ]; then \
		echo "pre-commit hooks already active (core.hooksPath=.github/hooks)"; \
	else \
		printf 'Enable this repo'\''s git hooks? Runs:\n  git config --local core.hooksPath .github/hooks\nProceed? [y/N] '; \
		read ans; \
		case "$$ans" in \
			[yY]|[yY][eE][sS]) git config --local core.hooksPath .github/hooks && echo "hooks enabled -> .github/hooks";; \
			*) echo "skipped";; \
		esac; \
	fi

bench:
	@uv run python ops/bench.py $(BENCH_ARGS)

pr-info:
	@echo "| Key | Value |"
	@echo "|-----|-------|"
	@printf "| OS | %s |\n" "$$(uname -a)"
	@printf "| Claude Code | %s |\n" "$$(claude --version 2>/dev/null || echo 'not installed')"
	@printf "| Terminal | TERM=$$TERM TERM_PROGRAM=$$TERM_PROGRAM SHELL=$$SHELL COLORTERM=$$COLORTERM |\n"
	@printf "| Locale | LANG=$$LANG LC_ALL=$$LC_ALL |\n"
	@printf "| Python | %s |\n" "$$(python3 -V 2>&1)"
	@printf "| uv | %s |\n" "$$(uv --version 2>/dev/null || echo 'not installed')"

demo:
	@uv run python3 ops/demo.py

# Renders every scenario .txt (plus per-theme kitchen-sink renders) into demo/.
# Set DEMO_ONLY=<scenario-name> to render just one scenario's .txt, e.g.
#   DEMO_ONLY=tasks make demo/img
# With DEMO_ONLY set, also emits a deterministic PNG screenshot next to the .txt
# (demo/<scenario>.png) via ops/ansi_png.py — handy for before/after PR shots.
# Font/size/colours are overridable; see ops/ansi_png.py for the env knobs:
#   DEMO_ONLY=tasks YAS_DEMO_FONT='FiraCode Nerd Font Mono' make demo/img
# Set SKIP_PNG=1 to skip the PNG conversion step (still requires DEMO_ONLY):
#   SKIP_PNG=1 DEMO_ONLY=tasks make demo/img
DEMO_DIR = $(if $(filter subagent-tree-%,$(DEMO_ONLY)),demo/subagents,demo)

demo/img:
	@uv run python3 ops/demo.py --snapshots demo/
	@if [ -n "$(DEMO_ONLY)" ] && [ -z "$(SKIP_PNG)" ]; then \
		uv run python3 ops/ansi_png.py $(DEMO_DIR)/$(DEMO_ONLY).txt $(DEMO_DIR)/$(DEMO_ONLY).png; \
	fi

# Same PNG as demo/img, but rendered inside Docker (ops/ansi-png.Dockerfile) so
# it does not depend on the host's ImageMagick policy or installed fonts.
# Requires DEMO_ONLY; the scenario text is rendered on the host first.
#   DEMO_ONLY=tasks make demo/png-docker
# YAS_DEMO_* env vars (see ops/ansi_png.py) are passed through if set.
demo/png-docker:
	@test -n "$(DEMO_ONLY)" || { echo "demo/png-docker: set DEMO_ONLY=<scenario>" >&2; exit 1; }
	@docker build -q -t yas-ansi-png - < ops/ansi-png.Dockerfile >/dev/null
	@SKIP_PNG=1 $(MAKE) demo/img
	@docker run --rm -u "$$(id -u):$$(id -g)" -v "$(CURDIR):/w" -w /w \
		$$(env | grep -o '^YAS_DEMO_[A-Z]*' | sed 's/^/-e /') \
		yas-ansi-png python3 ops/ansi_png.py $(DEMO_DIR)/$(DEMO_ONLY).txt $(DEMO_DIR)/$(DEMO_ONLY).png
	@echo "$(DEMO_DIR)/$(DEMO_ONLY).png"

# Renders one scenario at every max_width in a range into a single gzipped,
# delimited archive (demo/widths.txt.gz) -- the width sweep used to catch layout
# breakage that only shows up at particular column counts.
#   make demo/widths                       # kitchen-sink, widths 1-350
#   DEMO_ONLY=tasks make demo/widths       # a different scenario
#   FROM=40 TO=120 JOBS=8 make demo/widths # a narrower range / less parallelism
# Inspect the archive with the same script:
#   ./f.sh play | ./f.sh extract <width> | ./f.sh changes
demo/widths:
	@DEMO="$(or $(DEMO_ONLY),kitchen-sink)" ./ops/f.sh render

# Points a Claude config dir's settings.json at THIS working copy, so edits here
# are live without reinstalling the plugin. Thin wrapper over the installer's
# wire-only mode (CLAUDE_PLUGIN_ROOT = this repo), which owns the atomic
# backup/validate/restore write of statusLine + the YAS prompt hook.
#   make dev/wire                                   # ~/.claude (or $CLAUDE_CONFIG_DIR)
#   CLAUDE_CONFIG_DIR=~/.claude.work make dev/wire  # a different config dir
#   DRY_RUN=1 make dev/wire                         # preview, writes nothing
dev/wire:
	@CLAUDE_PLUGIN_ROOT="$(CURDIR)" \
		CLAUDE_CONFIG_DIR="$(or $(CLAUDE_CONFIG_DIR),$(HOME)/.claude)" \
		bash ops/install.sh --wire-only $(if $(DRY_RUN),--dry-run,)

test:
	@uv run pytest -q

statusline/test:
	@uv run python ops/demo.py

mon/run:
	uv run python claude/mon.py

# usage:
# VERSION=0.X.Y make version/bump
version/bump:
	# update plugin.json -- anchored on the "version" key rather than the old
	# value, so a plugin.json that has already drifted still gets corrected
	# (a by-value substitution silently no-ops once it stops matching).
	sed -i -E 's/^([[:space:]]*)"version"[[:space:]]*:.*/\1"version": "$(VERSION)"/' .claude-plugin/plugin.json
	# update the runtime copy (claude/yas/constants.py isn't pip/uv-installed --
	# ops/install.sh runs the loose files directly, so this can't read the
	# version via importlib.metadata and has to carry its own literal).
	# Anchored on the VERSION line itself rather than the old value, so it
	# doesn't matter whether this runs before or after `uv version` mutates
	# pyproject.toml below.
	sed -i "s/^VERSION[[:space:]]*=.*/VERSION    = '$(VERSION)'/" claude/yas/constants.py
	# update pyproject.toml & uv.lock
	uv version $(VERSION)
	@uv lock && uv sync --all-groups
	@git add .claude-plugin/plugin.json claude/yas/constants.py pyproject.toml uv.lock
	@git commit -m "Bump version to $(VERSION)"
	@git push

.PHONY: hooks bench pr-info demo demo/img demo/widths dev/wire test statusline/test mon/run version/bump
