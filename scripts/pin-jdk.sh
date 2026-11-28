#!/bin/sh
# Ensure a pinned JDK major version exists; print JAVA_HOME.
#
# The exam fixture's Gradle version rejects a newer JDK, so the JDK major is
# fixed per run instead of taken from the ambient environment: an ambient
# JAVA_HOME counts only when it has the requested major, otherwise a Temurin
# copy is downloaded once into <repo>/vendor/jdk/ (gitignored).
#
# Usage: pin-jdk.sh [major] [vendor-dir]
#   default major: 17
#   default vendor-dir: <repo-root>/vendor/jdk
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
MAJOR="${1:-17}"
VENDOR="${2:-$ROOT/vendor/jdk}"

pick() {
  for cand in "$VENDOR"/jdk-*/Contents/Home "$VENDOR"/jdk-* "${JAVA_HOME:-}"; do
    [ -n "$cand" ] && [ -x "$cand/bin/java" ] || continue
    been="$("$cand/bin/java" -version 2>&1 | head -1 | sed -E 's/.*"([0-9]+)\..*/\1/')"
    if [ "$been" = "$MAJOR" ]; then
      echo "$cand"
      return 0
    fi
  done
  return 1
}

if found="$(pick)"; then
  echo "JAVA_HOME=$found"
  exit 0
fi

case "$(uname -s)" in
  Darwin) os=mac ;;
  Linux)  os=linux ;;
  *) echo "unsupported OS: $(uname -s)" >&2; exit 1 ;;
esac
case "$(uname -m)" in
  arm64|aarch64) arch=aarch64 ;;
  x86_64|amd64)  arch=x64 ;;
  *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac

echo "Downloading Temurin $MAJOR ($os $arch)..."
mkdir -p "$VENDOR/dl"
curl -fL --silent --show-error -o "$VENDOR/dl/temurin.tar.gz" \
  "https://api.adoptium.net/v3/binary/latest/$MAJOR/ga/$os/$arch/jdk/hotspot/normal/eclipse?project=jdk"
tar -xzf "$VENDOR/dl/temurin.tar.gz" -C "$VENDOR"
rm -rf "$VENDOR/dl"

found="$(ls -d "$VENDOR"/jdk-*/Contents/Home "$VENDOR"/jdk-* 2>/dev/null | sort | tail -1 || true)"
if ! "$found/bin/java" -version >/dev/null 2>&1; then
  echo "JDK install failed" >&2
  exit 1
fi
"$found/bin/java" -version 2>&1 | head -1
echo "JAVA_HOME=$found"
