#!/bin/sh
# Write source/nicehash/local.properties so Gradle can find the Android SDK.
#
# The fixture's Gradle build fails with "SDK location not found" when neither
# ANDROID_HOME nor local.properties is set. local.properties is gitignored in
# the exam, so this file never pollutes any branch: it is a run precondition,
# not a change to the solution.
#
# Usage: prepare-android.sh [exam-copy] [android-sdk]
#   exam-copy: default ./evals inside the current run directory
#   android-sdk: default $ANDROID_HOME, $ANDROID_SDK_ROOT, or a well-known path
set -eu

EXAM="${1:-evals}"
PROJECT="$EXAM/source/nicehash"

find_sdk() {
  for cand in "${2:-}" "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" \
              "$HOME/Library/Android/sdk" "$HOME/Android/Sdk"; do
    if [ -n "$cand" ] && [ -d "$cand/platforms" ]; then
      echo "$cand"
      return 0
    fi
  done
  return 1
}

[ -d "$PROJECT" ] || { echo "fixture not found: $PROJECT" >&2; exit 1; }

SDK="$(find_sdk "${2:-}")" || {
  echo "Android SDK not found. Set ANDROID_HOME or pass the path:" >&2
  echo "  $0 $EXAM /path/to/android/sdk" >&2
  exit 1
}

printf 'sdk.dir=%s\n' "$SDK" > "$PROJECT/local.properties"
echo "wrote $PROJECT/local.properties"
echo "sdk.dir=$SDK"
