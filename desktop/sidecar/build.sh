#!/usr/bin/env bash
# Build the Python reference sidecar for parity/dev use.
# The desktop app runs the Rust host and does not bundle or launch this sidecar.
set -euo pipefail

SIDECAR_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SIDECAR_DIR/../.." && pwd)"
ENGINE_SRC="$REPO_ROOT/engine/src"
BUILD_DIR="$SIDECAR_DIR/build"
DIST_DIR="$BUILD_DIR/dist"
WORK_DIR="$BUILD_DIR/work"
SPEC_DIR="$BUILD_DIR/spec"
OUT_DIR="${OUT_DIR:-$REPO_ROOT/desktop/src-tauri/binaries}"
NAME="${NAME:-autotest-core}"

if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x "$REPO_ROOT/engine/.venv/bin/python" ]]; then
    PYTHON="$REPO_ROOT/engine/.venv/bin/python"
  else
    PYTHON="python3"
  fi
fi

if ! "$PYTHON" -c "import PyInstaller" >/dev/null 2>&1; then
  echo "PyInstaller 未安装：$PYTHON -m pip install pyinstaller" >&2
  exit 1
fi

if ! command -v rustc >/dev/null 2>&1; then
  echo "找不到 rustc；参照二进制命名需要 target triple" >&2
  exit 1
fi
TRIPLE="$(rustc -vV | awk '/^host:/ {print $2}')"
if [[ -z "$TRIPLE" ]]; then
  echo "无法从 rustc -vV 解析 host triple" >&2
  exit 1
fi

mkdir -p "$DIST_DIR" "$WORK_DIR" "$SPEC_DIR" "$OUT_DIR"

echo "python  = $PYTHON"
echo "engine  = $ENGINE_SRC"
echo "triple  = $TRIPLE"

cd "$SIDECAR_DIR"
"$PYTHON" -m PyInstaller \
  --noconfirm --clean --onefile \
  --name "$NAME" \
  --paths "$SIDECAR_DIR" \
  --paths "$ENGINE_SRC" \
  --distpath "$DIST_DIR" \
  --workpath "$WORK_DIR" \
  --specpath "$SPEC_DIR" \
  autotest_core/__main__.py

SUFFIX=""
case "$TRIPLE" in
  *windows*) SUFFIX=".exe" ;;
esac
BUILT="$DIST_DIR/$NAME$SUFFIX"
TARGET="$OUT_DIR/$NAME-$TRIPLE$SUFFIX"
cp -f "$BUILT" "$TARGET"

echo ""
echo "sidecar -> $TARGET"
echo "仅作参照：桌面端不打包、也不启动 Python sidecar。"
