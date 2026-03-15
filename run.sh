#!/usr/bin/env bash
# =============================================================================
# run.sh — Playlist RTMP launch script
#
# Handles:
#   - Virtual environment activation
#   - Display server detection (X11 / Wayland)
#   - Raspberry Pi specific env variables
#   - mpv/libmpv library path resolution
#   - Clean error messages if dependencies are missing
#
# Usage:
#   ./run.sh              # Normal launch
#   ./run.sh --rpi        # Force Raspberry Pi mode (lightweight)
#   ./run.sh --no-preview # Disable video preview
#   ./run.sh --debug      # Enable debug logging
#   ./run.sh --help
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"
PYTHON=""

# ─── Colors ────────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

info()  { echo -e "${BLUE}[INFO]${RESET}  $*"; }
warn()  { echo -e "${YELLOW}[WARN]${RESET}  $*"; }
error() { echo -e "${RED}[ERROR]${RESET} $*" >&2; }
ok()    { echo -e "${GREEN}[OK]${RESET}    $*"; }

# ─── Parse arguments ───────────────────────────────────────────────────────
FORCE_RPI=false
NO_PREVIEW=false
DEBUG_MODE=false
EXTRA_ARGS=()

for arg in "$@"; do
    case "$arg" in
        --rpi)        FORCE_RPI=true ;;
        --no-preview) NO_PREVIEW=true ;;
        --debug)      DEBUG_MODE=true ;;
        --help|-h)
            echo "Usage: $0 [--rpi] [--no-preview] [--debug] [--help]"
            echo ""
            echo "  --rpi         Force Raspberry Pi lightweight mode"
            echo "  --no-preview  Disable video preview (saves CPU)"
            echo "  --debug       Enable verbose debug logging"
            echo "  --help        Show this help"
            exit 0
            ;;
        *) EXTRA_ARGS+=("$arg") ;;
    esac
done

# ─── Pre-flight checks ─────────────────────────────────────────────────────

# 1. Virtual environment
if [ -d "$VENV_DIR" ]; then
    PYTHON="$VENV_DIR/bin/python"
    ok "Virtual environment found: .venv"
elif command -v python3 &>/dev/null; then
    PYTHON="python3"
    warn "No .venv found — using system Python. Run ./install.sh first for best results."
else
    error "Python not found. Run ./install.sh first."
    exit 1
fi

# 2. FFmpeg check
if ! command -v ffmpeg &>/dev/null; then
    error "ffmpeg not found. Run: sudo apt install ffmpeg"
    exit 1
fi

# 3. libmpv check (use find — ldconfig exit code is unreliable in some shells)
if ! find /usr/lib /lib /usr/local/lib -name "libmpv.so*" 2>/dev/null | grep -q libmpv; then
    warn "libmpv not detected. Install with: sudo apt install libmpv2"
fi

# 4. PySide6 check
if ! $PYTHON -c "import PySide6" 2>/dev/null; then
    error "PySide6 not available. Run ./install.sh to install dependencies."
    exit 1
fi

# ─── Display server detection ──────────────────────────────────────────────

# Detect if running under Wayland
WAYLAND=false
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; then
    WAYLAND=true
fi

# Set Qt platform for best compatibility
if [ "$WAYLAND" = true ]; then
    # Force X11 backend via XWayland — mpv wid embedding not stable on native Wayland
    export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"
    info "Wayland detected — using XCB (XWayland) for mpv compatibility"
else
    export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"
fi

# ─── Raspberry Pi detection ────────────────────────────────────────────────

ARCH="$(uname -m)"
IS_RPI=false

if [ "$FORCE_RPI" = true ]; then
    IS_RPI=true
elif [ -f /proc/device-tree/model ] && grep -qi "raspberry" /proc/device-tree/model 2>/dev/null; then
    IS_RPI=true
elif [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "armv7l" ]; then
    IS_RPI=true
    warn "ARM architecture detected — consider --rpi flag if performance is poor"
fi

if [ "$IS_RPI" = true ]; then
    info "Raspberry Pi mode active"
    # Tune for RPi: reduce Qt rendering overhead
    export QT_QUICK_BACKEND="${QT_QUICK_BACKEND:-software}"
    export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-0}"
    # Disable Qt animations for snappier UI
    export QT_STYLE_OVERRIDE="${QT_STYLE_OVERRIDE:-fusion}"
fi

# ─── Environment variables ─────────────────────────────────────────────────

# Help python-mpv find libmpv if installed in non-standard path
if [ -d "$VENV_DIR" ]; then
    # Check if libmpv is in /usr/lib or /usr/local/lib
    for mpv_path in /usr/lib/x86_64-linux-gnu /usr/lib/aarch64-linux-gnu /usr/lib/arm-linux-gnueabihf /usr/local/lib; do
        if [ -f "$mpv_path/libmpv.so" ] || ls "$mpv_path"/libmpv.so.* 2>/dev/null | head -1 | grep -q libmpv; then
            export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:+$LD_LIBRARY_PATH:}$mpv_path"
            break
        fi
    done
fi

# Qt high-DPI
export QT_AUTO_SCREEN_SCALE_FACTOR="${QT_AUTO_SCREEN_SCALE_FACTOR:-1}"

# Suppress Qt accessibility warnings (cosmetic)
export QT_ACCESSIBILITY="${QT_ACCESSIBILITY:-0}"

# Python unbuffered output (so logs appear in real time)
export PYTHONUNBUFFERED=1

# libmpv requires LC_NUMERIC=C — segfaults otherwise on non-C locales (fr_FR, etc.)
export LC_NUMERIC=C

# ─── Build Python arguments ────────────────────────────────────────────────

PYTHON_ARGS=()

# Inject runtime overrides via environment for app.py to pick up
if [ "$IS_RPI" = true ] || [ "$FORCE_RPI" = true ]; then
    export PLAYLIST_RTMP_LIGHTWEIGHT=1
fi

if [ "$NO_PREVIEW" = true ]; then
    export PLAYLIST_RTMP_NO_PREVIEW=1
fi

if [ "$DEBUG_MODE" = true ]; then
    export PLAYLIST_RTMP_DEBUG=1
    info "Debug mode enabled"
fi

# ─── Launch ────────────────────────────────────────────────────────────────

echo -e "\n${BOLD}${GREEN}Starting Playlist RTMP…${RESET}"
info "Python  : $($PYTHON --version)"
info "FFmpeg  : $(ffmpeg -version 2>&1 | head -1 | cut -d' ' -f3)"
info "Display : ${DISPLAY:-unset} | Wayland: $WAYLAND | Platform: ${QT_QPA_PLATFORM:-default}"
info "RPi mode: $IS_RPI"
echo ""

cd "$SCRIPT_DIR"

# Activate venv if present (makes 'python' available for subprocesses)
if [ -d "$VENV_DIR" ]; then
    # shellcheck disable=SC1091
    source "$VENV_DIR/bin/activate"
fi

exec "$PYTHON" app.py "${PYTHON_ARGS[@]}" "${EXTRA_ARGS[@]}"
