#!/usr/bin/env bash
# Render before/after PNGs for one or more demo variants, combine each pair into
# a single side-by-side image in a local directory, then print a markdown table.
# Nothing is committed or pushed; `gh pr create --attach` uploads the images.
#
#   shoot.sh [--base <ref>] <out_dir> <variant>...
#
# --base    ref for the "before" side. Default origin/dev; use origin/main for a
#           hotfix.
# out_dir   e.g. .scratch/<branch-shelf>/pr-screenshots
# variant = LABEL:SCENARIO:ENV      (ENV optional)
#   LABEL     basename for the png + table row label      (e.g. narrow, claude-dark)
#   SCENARIO  ops/demo.py scenario name                   (e.g. kitchen-sink)
#   ENV       space-separated YAS_* knobs, may be empty   (e.g. 'YAS_MAX_WIDTH=40')
#
# Example:
#   shoot.sh .scratch/feat-x/pr-screenshots \
#     'kitchen-sink:kitchen-sink:' \
#     'narrow:kitchen-sink:YAS_MAX_WIDTH=40'
#
# "after"  = current working tree (the branch).
# "before" = the base ref, rendered in a throwaway git worktree.
#
# Output layout:
#   <out_dir>/<label>.png          combined before|after image (attached to the PR)
#   <out_dir>/before/<label>.png   raw before half (kept for reference)
#   <out_dir>/after/<label>.png    raw after half  (kept for reference)
#
# The table's image references are ./<out_dir name>/<label>.png, so the PR body
# file must be in the parent directory of <out_dir>. The absolute PNG paths are
# printed to stderr.
#
# The combined image is: each half topped by a small "before"/"after" heading,
# joined side by side with a visible vertical separator strip (ImageMagick).
# A before render that fails (e.g. a scenario new to this branch) yields a
# placeholder "not on <base>" left half rather than aborting.
set -euo pipefail

usage() { echo "usage: shoot.sh [--base <ref>] <out_dir> <variant>..." >&2; exit 2; }

base='origin/dev'
if [ "${1:-}" = '--base' ]; then
  [ $# -ge 2 ] || usage
  base=$2; shift 2
fi
[ $# -ge 2 ] || usage

out_dir=$1; shift
yas_root=$(git rev-parse --show-toplevel)
mkdir -p "$out_dir/before" "$out_dir/after"
out_dir=$(cd "$out_dir" && pwd)
before_dir="$out_dir/before"
after_dir="$out_dir/after"
ref_dir="./$(basename "$out_dir")"

wt="$(mktemp -d)/yas-base"
git -C "$yas_root" worktree add -q --detach "$wt" "$base"
trap 'git -C "$yas_root" worktree remove --force "$wt" >/dev/null 2>&1 || true' EXIT

# Deterministic styling for headings / separator.
bg='#181818'; fg_txt='#c8c8c8'; sep='#444444'
title_h=28; sep_w=6

render() { # <tree-dir> <scenario> <env> <out-png>
  # $3 is a space-separated list of knobs: word splitting is intended.
  # shellcheck disable=SC2086
  ( cd "$1" && env $3 DEMO_ONLY="$2" make demo/img >/dev/null 2>&1 ) || return 1
  if [ -f "$1/demo/$2.png" ]; then
    cp "$1/demo/$2.png" "$4"
  elif [ -f "$1/demo/subagents/$2.png" ]; then
    cp "$1/demo/subagents/$2.png" "$4"
  else
    return 1
  fi
}

titled() { # <in-png> <title> <out-png>  — stack a small heading bar on top
  local w; w=$(magick identify -format '%w' "$1")
  magick -size "${w}x${title_h}" "xc:$bg" -fill "$fg_txt" -pointsize 16 \
    -gravity center -annotate 0 "$2" "$1" -background "$bg" -append "$3"
}

combine() { # <before-png-or-empty> <after-png> <out-png>
  local tmp; tmp=$(mktemp -d)
  if [ -n "$1" ]; then
    titled "$1" "before" "$tmp/b.png"
  else
    local w h
    w=$(magick identify -format '%w' "$2"); h=$(magick identify -format '%h' "$2")
    magick -size "${w}x${h}" "xc:$bg" -fill "$fg_txt" -pointsize 16 \
      -gravity center -annotate 0 "(not on ${base#origin/})" "$tmp/raw.png"
    titled "$tmp/raw.png" "before" "$tmp/b.png"
  fi
  titled "$2" "after" "$tmp/a.png"
  local h; h=$(magick identify -format '%h' "$tmp/b.png")
  local h2; h2=$(magick identify -format '%h' "$tmp/a.png")
  [ "$h2" -gt "$h" ] && h=$h2
  magick "$tmp/b.png" -size "${sep_w}x${h}" "xc:$sep" "$tmp/a.png" \
    -background "$bg" -gravity north +append "$3"
  rm -rf "$tmp"
}

rows=()
pngs=()
for variant in "$@"; do
  IFS=: read -r label scenario env <<< "$variant"
  echo ">> $label  (scenario=$scenario${env:+ env=$env})" >&2

  render "$yas_root" "$scenario" "$env" "$after_dir/$label.png" \
    || { echo "   ERROR: after render failed for $label" >&2; exit 1; }

  before_png="$before_dir/$label.png"
  if ! render "$wt" "$scenario" "$env" "$before_png"; then
    echo "   note: before render failed on $base (new to this branch?) — placeholder half" >&2
    rm -f "$before_png"
    before_png=""
  fi

  combine "$before_png" "$after_dir/$label.png" "$out_dir/$label.png"
  rows+=("| $label | ![${label}]($ref_dir/$label.png) |")
  pngs+=("$out_dir/$label.png")
done

# PNG paths on stderr, markdown table on stdout: the handoff artifacts.
echo >&2
printf '%s\n' "${pngs[@]}" >&2
echo
echo "|  | before / after |"
echo "|--|----------------|"
printf '%s\n' "${rows[@]}"
