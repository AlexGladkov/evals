#!/bin/sh
# Create a writable working copy of the exam for one run.
# Solutions live only in the copy; the source clone stays untouched.
#
# Usage: new-run-copy.sh <exam-repo> <run-dir>
#   exam-repo: a clone of this repository (branches are created inside the copy)
#   run-dir example: work/2026-11-24-model-harness-1.0
#
# The copy is a plain clone of the source clone at its committed HEAD. A run
# starts from a committed base, so the source must be clean: an uncommitted
# change is an error, not something to smuggle into the copy. Ignored paths
# (vendor/, work/, runs/, build output) are not cloned, so a run copy is a few
# megabytes, not the whole checkout with a vendored JDK.
set -eu

[ $# -eq 2 ] || { echo "usage: $0 <exam-repo> <run-dir>" >&2; exit 2; }
SRC="$1"
RUN="$2"
DST="$RUN/evals"

[ -d "$SRC/.git" ] || { echo "not a git clone: $SRC" >&2; exit 1; }
[ -e "$DST" ] && { echo "run copy already exists: $DST" >&2; exit 1; }

if [ -n "$(git -C "$SRC" status --porcelain --untracked-files=no)" ]; then
  echo "error: uncommitted tracked changes in $SRC — commit them before a run" >&2
  git -C "$SRC" status --short --untracked-files=no >&2
  exit 1
fi

mkdir -p "$RUN"

# A local clone copies the objects, not the working tree junk.
git clone --quiet --no-hardlinks "$SRC" "$DST"
chmod -R u+w "$DST"

BASE_COMMIT="$(git -C "$SRC" rev-parse HEAD)"
COPY_HEAD="$(git -C "$DST" rev-parse HEAD)"
if [ "$COPY_HEAD" != "$BASE_COMMIT" ]; then
  echo "error: copy HEAD $COPY_HEAD differs from source HEAD $BASE_COMMIT" >&2
  exit 1
fi

echo "base commit: $BASE_COMMIT"
echo "run copy:    $DST"
