---
name: yas-pr
description: Assemble a pull request that follows this repo's PR template, then open it as a draft. Use when the user wants to open, create, submit, or raise a PR for the current branch.
---

# YAS PR

Fill in this repo's PR template from the current branch, then open a draft PR. Do not invent
the template structure — read it from the repo so the two never drift.

## Steps

1. **Sanity-check the branch and hooks.** Confirm the current branch is not `main` or `dev` and
   has commits ahead of its base. Feature work targets `dev` (the integration branch), so use
   `origin/dev` as the base by default; a hotfix may target `origin/main`. If the branch has no
   diff, stop and tell the user. Also check `git config --local --get core.hooksPath`; if it
   isn't `.github/hooks`, offer to run `make hooks` so the contributor gets pre-commit checks
   (don't enable it without their yes). Then check `gh --version`: this flow needs `gh` 2.99.0
   or newer (for `--attach`). If it is older, stop and tell the user to upgrade `gh`.

2. **Read the template.** Load `.github/pull_request_template.md`. This is the single source of
   truth for the section structure — mirror its headings exactly.

3. **Draft Context and Changes.** From `git diff <base>...HEAD` (normally `dev`; `main` for a
   hotfix) plus the conversation:
   - **Context** — *why* the change is needed; the higher-level goal/problem. Link the related
     issue/PRD (`.scratch/<feature>/...`) if one exists. If this PR bumps the version (step 8),
     reference the new version number here.
   - **Changes** — *what* changed and *how* it works. Group related changes and give each group
     its own `###` (H3) heading. Under each heading, break the distinct points out into bullet
     points rather than one long run-on sentence — a wall of text is hard to read.
   Present these as a draft for the user to edit; don't fabricate motivation you can't infer.

4. **Embed system info.** Run `make pr-info` and paste its output into the System info fenced
   block verbatim.

5. **Run tests.** Run `uv run pytest`. If green, tick the tests checkbox. If red, show the
   failures and ask the user whether to fix first or proceed. Optionally also run `uv run ruff
   check` and `uv run mypy .` and note results.

6. **Benchmark.** Run `make bench BENCH_ARGS=--base=dev` for a feature PR (or `make bench` for
   a hotfix against `main`) — it times this branch vs that base via a throwaway git worktree.
   If `hyperfine` is not on PATH, `bench.py` prints an install hint and falls back to a Python
   timer — before letting it fall back, offer to install hyperfine (`apt`/`brew`/`cargo`) and ask
   the user; only fall back if they decline. Paste the paste-ready table into the Benchmark
   block. Tick "N/A — no performance-relevant change" instead only for docs/config-only PRs.

7. **Before/after screenshots.** For any visible rendering/layout/glyph change, fill the
   **Screenshots / recording** section by **delegating to the `pr-screenshotter` agent** (see
   its own file for what it does; tell it the base). It returns the absolute PNG paths and a
   table. Drop the table **verbatim** into the Screenshots / recording section, and keep the
   paths for step 9.

   - Don't render images yourself — that's the agent's whole job; you just place the table it
     returns. Its relative image references are rewritten by `--attach`, so don't change them.
   - If the change isn't visible (logic/docs/config-only), skip this and tick the section's
     "N/A — no visible change" escape honestly.

8. **Bump the version (only if the statusline's behaviour changed).** If the diff changes the
   statusline tool or its behaviour — anything a user would notice (rendering, layout, glyphs,
   config knobs, new stats, output format) — bump the version before creating the PR. Work out
   the next version from the current one (`uv version --short`) per semver, then run
   `VERSION=0.X.Y make version/bump`. This is an outward-facing action — it commits **and pushes**
   the bump (`plugin.json`, `pyproject.toml`, `uv.lock`) — so confirm the new number with the user
   before running it. Then reference the new version in the Context section.

   - Skip the bump for developer-only changes that users never see: tests, the Makefile, hooks,
     CI, dev deps, docs, OpenSpec specs, etc. When in doubt about whether a change is user-facing,
     ask rather than bumping blindly.

9. **Confirm, then create the draft.** Show the fully assembled body (Screenshots section already
   populated with the agent's table) and list the images that will be uploaded. Save the body to
   `.scratch/<branch-shelf>/pr-body.md` (the image references are relative to that directory).
   After the user confirms, run the command below (`--base main` only for a hotfix), with one
   `--attach` per PNG (at most 50; none if there are no screenshots):

   ```bash
   gh pr create --draft --base dev --title '<title>' \
     --body-file .scratch/<branch-shelf>/pr-body.md \
     --attach .scratch/<branch-shelf>/pr-screenshots/<label>.png
   ```

   Print the PR URL and tell the user to click "Ready for review" when done. If some uploads
   fail, the PR is still created and `gh` exits non-zero but prints the URL. Do not run
   `gh pr create` again; add the missing images with `gh pr edit` (below).

## Refreshing screenshots on an existing PR

`gh pr edit --attach` without a body flag keeps the current body and appends the images to it.
To replace the old images instead:

1. Re-run step 7.
2. Save the current body: `gh pr view <number> --json body -q .body > .scratch/<branch-shelf>/pr-body.md`.
3. In that file, replace the Screenshots / recording table with the new table.
4. After the user confirms, run `gh pr edit <number> --body-file .scratch/<branch-shelf>/pr-body.md`
   with one `--attach` per PNG.

To add only the images that failed to upload, do steps 2 and 4, with the relative references
for those images in the body and one `--attach` for each of them.

## Checking the upload

After `gh pr create` or `gh pr edit`, confirm that every image reference was rewritten:

```bash
gh pr view <number> --json body -q .body | grep -n 'pr-screenshots/'
```

- No output means every reference now points at an uploaded asset
  (`https://github.com/user-attachments/assets/<id>`).
- A line that still contains `./pr-screenshots/<label>.png` was not matched to an attachment.
  Check that the `--attach` path names the same file that the body references, then add it with
  `gh pr edit` as above.

This flow was verified on PR #154 with `gh` 2.108.0: a body reference
`![kitchen-sink](./pr-screenshots/kitchen-sink.png)` in the `--body-file`, with
`--attach .scratch/<branch-shelf>/pr-screenshots/kitchen-sink.png`, was rewritten to an uploaded
asset. It also works on a PR that is already merged.

## Notes

- Keep checkbox N/A escapes honest — only tick "N/A — no behaviour change" / "N/A — no visible
  change" when that's actually true.
- `gh pr create --draft` is an outward-facing action (it also uploads the attached images): never
  run it, or `gh pr edit`, before the user confirms the body.
