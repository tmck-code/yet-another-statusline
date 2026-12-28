---
name: yas-pr-screenshots
description: Generate before/after PNG screenshots for a YAS branch's rendering changes into a local scratch directory, and hand back the PNG paths plus a markdown before/after table that `gh pr create --attach` can use in the PR description. Use when the user wants real image screenshots (not ANSI-stripped text) attached to a YAS pull request, or asks to shoot/capture before-after statusline screenshots for a branch.
---

# YAS PR screenshots

Render the statusline on the base branch ("before") and on the current branch ("after") as
deterministic PNGs in the branch's scratch shelf, and emit a markdown table that another
worker (e.g. the **yas-pr** skill) puts into the PR body. The images are uploaded later by
the `--attach` flag of `gh`. PNGs come from `DEMO_ONLY=<scenario> make demo/img` (via
`ops/ansi_png.py` — needs ImageMagick `magick` + a Mono Nerd Font).

## Steps

1. **Resolve the base and output directory.** The base is `origin/dev`; use `origin/main`
   for a hotfix. Run `git fetch -q origin`. The output directory is
   `.scratch/<branch-shelf>/pr-screenshots/` under the repo root.

2. **Pick variants.** Always shoot `kitchen-sink`. Then read `git diff --stat <base>...HEAD`
   (and the diff) and add the variants most relevant to what changed — map area → variant:

   | Branch touches | Add variant `LABEL:SCENARIO:ENV` |
   |---|---|
   | subagents / openspec / tasks / workflows | `subagents:subagents:` · `openspec:openspec:` · `tasks:tasks:` · `workflows:workflows:` |
   | context fill / soft limit / token window | `full-context:full-context:` (or `YAS_SOFT_LIMIT=`) |
   | config parsing / errors | `config-error:config-error:` |
   | narrow width / truncation | `narrow:kitchen-sink:YAS_MAX_WIDTH=40` |
   | full width | `full-width:kitchen-sink:YAS_FULL_WIDTH=1` |
   | justify / labels | `justify:kitchen-sink:YAS_JUSTIFY=1` · `labels:kitchen-sink:YAS_LABELS=1` |
   | theme / gradient / colour | `theme-<name>:kitchen-sink:YAS_THEME=<name>` |
   | glyph mode | `github:kitchen-sink:YAS_GLYPH_MODE=github` |
   | model / thinking | `opus-thinking:opus-thinking:` · `sonnet-thinking:sonnet-thinking:` |

   Use the same ENV on both sides so the diff is purely the content change. Scenario
   names: `ops/demo.py` `SCENARIOS` (kitchen-sink, tasks, openspec, subagents, workflows,
   full-context, config-error, sonnet-thinking, opus-thinking, …).

3. **Render.** From the YAS repo root run the helper with the chosen variants (add
   `--base origin/main` before the directory for a hotfix):

   ```bash
   .claude/skills/yas-pr-screenshots/scripts/shoot.sh .scratch/<branch-shelf>/pr-screenshots \
     'kitchen-sink:kitchen-sink:' 'narrow:kitchen-sink:YAS_MAX_WIDTH=40' 'subagents:subagents:'
   ```

   For each variant it renders after (current tree) and before (a throwaway worktree of the
   base), then combines the pair into ONE wide PNG — before and after side by side,
   each half topped by a small "before" / "after" heading, joined by a visible vertical
   separator strip (ImageMagick `magick`, deterministic). The combined image is
   `pr-screenshots/<label>.png` (the raw halves are also kept under
   `pr-screenshots/{before,after}/` for reference, but the table embeds only the
   combined image). It prints the absolute PNG paths to stderr and the markdown table to
   stdout: a blank-headed left column holding the variant label, one row per variant. A
   before render that fails (scenario new to the branch) yields a "(not on dev)" or
   "(not on main)" placeholder left half instead of aborting.

   ```
   |  | before / after |
   |--|----------------|
   | <label> | ![<label>](./pr-screenshots/<label>.png) |
   ```

   When the change is theme-wide, use the same scenario (usually `kitchen-sink`) across
   all rows and vary only `YAS_THEME`, labelling each row with the theme name.

4. **Hand off.** Output the absolute PNG paths and the table from step 3 verbatim as the
   final result so the PR-authoring worker can paste the table into the **Screenshots /
   recording** section and pass each path to `--attach`. Do **not** edit the PR body
   yourself — that's the next worker's job.

## Notes

- The image references are relative to the PR body file, so that file must be
  `.scratch/<branch-shelf>/pr-body.md` (the parent of `pr-screenshots/`). `gh` rewrites each
  reference to the uploaded asset.
- Prerequisite: `magick` on PATH (also used for the combine step) and a Mono Nerd Font
  installed (see `ops/ansi_png.py` env knobs).
