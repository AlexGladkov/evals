#!/bin/sh
# Create a writable working copy of the exam for one run.
# Solutions live only in the copy; the exam clone stays untouched.
#
# Usage: new-run-copy.sh <exam-repo> <run-dir>
#   exam-repo: a clone of this repository (branches are created inside the copy)
#   run-dir example: work/2026-11-24-model-harness-1.0
#
# Only tracked files plus local uncommitted changes go into the copy: ignored
# paths (vendor/, work/, runs/, build output) are skipped, so a run copy is a
# few megabytes, not the whole checkout with a vendored JDK.
#
# Local uncommitted changes are committed inside the COPY as a base commit.
# They must not stay uncommitted: the examinee runs `git add -A`, and a dirty
# baseline would leak harness files into every task diff.
set -eu

[ $# -eq 2 ] || { echo "usage: $0 <exam-repo> <run-dir>" >&2; exit 2; }
SRC="$1"
RUN="$2"
DST="$RUN/evals"

[ -d "$SRC/.git" ] || { echo "not a git clone: $SRC" >&2; exit 1; }
[ -e "$DST" ] && { echo "run copy already exists: $DST" >&2; exit 1; }

mkdir -p "$RUN"

# A local clone copies the objects, not the working tree junk.
git clone --quiet --no-hardlinks "$SRC" "$DST"
git -C "$DST" checkout --quiet "$(git -C "$SRC" rev-parse --abbrev-ref HEAD)"
chmod -R u+w "$DST"

if [ -n "$(git -C "$SRC" status --porcelain)" ]; then
  # Tracked modifications.
  git -C "$SRC" diff --binary HEAD | git -C "$DST" apply --whitespace=nowarn || {
    echo "error: uncommitted changes did not apply cleanly" >&2
    exit 1
  }
  # Deletions of tracked files are not part of `git diff` output.
  git -C "$SRC" diff --name-only --diff-filter=D HEAD -z \
    | while IFS= read -r -d '' f; do rm -f "$DST/$f"; done
  # Untracked files, except ignored ones (ignored = toolchain, results).
  git -C "$SRC" ls-files --others --exclude-standard -z \
    | while IFS= read -r -d '' f; do
        mkdir -p "$DST/$(dirname "$f")"
        cp -p "$SRC/$f" "$DST/$f"
      done

  git -C "$DST" add -A
  git -C "$DST" -c commit.gpgsign=false commit --quiet --no-verify \
    -m "run base: local changes from $(git -C "$SRC" rev-parse --abbrev-ref HEAD)"
  echo "base: local uncommitted changes committed in the copy"
fi

echo "base commit: $(git -C "$DST" log -1 --format=%H)"
echo "run copy:    $DST"
