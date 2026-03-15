#!/usr/bin/env bash
# =============================================================================
# install.sh — Playlist RTMP installation script
#
# Supports:
#   - Ubuntu 20.04 / 22.04 / 24.04 (x86_64)
#   - Raspberry Pi OS / Ubuntu (aarch64)
#
# Usage:
#   chmod +x install.sh
#   ./install.sh              # Standard installation
#   ./install.sh --rpi        # Raspberry Pi mode (lighter packages)
#   ./install.sh --no-venv    # Skip virtual environment creation
#   ./install.sh --help
# =============================================================================

set -euo pipefail

# ─── Colors ────────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

# ─── Flags ─────────────────────────────────────────────────────────────────
RPI_MODE=false
SKIP_VENV=false
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ─── Parse arguments ───────────────────────────────────────────────────────
for arg in "$@"; do
    case "$arg" in
        --rpi)      RPI_MODE=true ;;
        --no-venv)  SKIP_VENV=true ;;
        --help|-h)
            echo "Usage: $0 [--rpi] [--no-venv] [--help]"
            echo ""
            echo "  --rpi       Optimize install for Raspberry Pi (lighter packages)"
            echo "  --no-venv   Skip Python virtual environment creation"
            echo "  --help      Show this help"
            exit 0
            ;;
        *)
            echo -e "${RED}Unknown option: $arg${RESET}" >&2
            exit 1
            ;;
    esac
done

# ─── Helpers ───────────────────────────────────────────────────────────────
info()    { echo -e "${BLUE}[INFO]${RESET}  $*"; }
success() { echo -e "${GREEN}[OK]${RESET}    $*"; }
warn()    { echo -e "${YELLOW}[WARN]${RESET}  $*"; }
error()   { echo -e "${RED}[ERROR]${RESET} $*" >&2; }
step()    { echo -e "\n${BOLD}${CYAN}▶ $*${RESET}"; }

detect_arch() {
    local arch
    arch="$(uname -m)"
    case "$arch" in
        aarch64|arm64) echo "aarch64" ;;
        armv7l|armhf)  echo "armv7l" ;;
        x86_64)        echo "x86_64" ;;
        *)             echo "$arch" ;;
    esac
}

detect_ubuntu_version() {
    if [ -f /etc/os-release ]; then
        . /etc/os-release
        echo "${VERSION_ID:-unknown}"
    else
        echo "unknown"
    fi
}

is_raspberry_pi() {
    if [ -f /proc/device-tree/model ]; then
        grep -qi "raspberry" /proc/device-tree/model 2>/dev/null && return 0
    fi
    [ "$(detect_arch)" = "aarch64" ] || [ "$(detect_arch)" = "armv7l" ]
}

check_command() {
    command -v "$1" &>/dev/null
}

require_sudo() {
    if [ "$EUID" -ne 0 ]; then
        if ! check_command sudo; then
            error "This script needs sudo. Please run as root or install sudo."
            exit 1
        fi
        # Test sudo access before proceeding — avoids silent failures later
        if ! sudo -v; then
            error "sudo authentication failed. Please run the script again and enter your password."
            exit 1
        fi
        SUDO="sudo"
    else
        SUDO=""
    fi
}

# ─── Banner ────────────────────────────────────────────────────────────────
echo -e "${BOLD}"
echo "  ╔═══════════════════════════════════════╗"
echo "  ║       Playlist RTMP — Installer       ║"
echo "  ╚═══════════════════════════════════════╝"
echo -e "${RESET}"

ARCH="$(detect_arch)"
UBUNTU_VER="$(detect_ubuntu_version)"

info "Architecture : $ARCH"
info "Ubuntu       : $UBUNTU_VER"

if is_raspberry_pi || [ "$RPI_MODE" = true ]; then
    RPI_MODE=true
    warn "Raspberry Pi mode detected/enabled — using lighter configuration"
fi

# ─── Step 1: System prerequisites ──────────────────────────────────────────
step "Step 1/6 — System prerequisites"

require_sudo

$SUDO apt-get update -qq || warn "apt-get update failed (continuing anyway)"

# Core tools always needed
APT_PACKAGES=(
    python3
    python3-venv
    python3-pip
    python3-dev
    ffmpeg
    libmpv-dev
    libmpv2
    libgl1
    libgles2
    libdbus-1-3
    libxcb-cursor0
    libxcb-icccm4
    libxcb-image0
    libxcb-keysyms1
    libxcb-randr0
    libxcb-render-util0
    libxcb-xinerama0
    libxcb-xkb1
    libxkbcommon-x11-0
    git
)

# PySide6 system package — available on Ubuntu 22.04+
UBUNTU_MAJOR="${UBUNTU_VER%%.*}"
if [[ "$UBUNTU_MAJOR" -ge 22 ]] 2>/dev/null; then
    # Prefer system PySide6 on RPi to avoid long pip compile
    if [ "$RPI_MODE" = true ]; then
        APT_PACKAGES+=(python3-pyside6.qtcore python3-pyside6.qtwidgets python3-pyside6.qtgui)
    fi
fi

info "Installing system packages…"
if ! $SUDO apt-get install -y --no-install-recommends "${APT_PACKAGES[@]}"; then
    error "apt-get install failed. Check the output above for details."
    error "You can run manually: sudo apt install ${APT_PACKAGES[*]}"
    exit 1
fi

# Refresh ldconfig cache so newly installed libs are found
$SUDO ldconfig

success "System packages installed"

# ─── Step 2: Python version check ──────────────────────────────────────────
step "Step 2/6 — Python version check"

# Find best available Python (3.11 preferred, 3.12 accepted, 3.10 minimum)
PYTHON_BIN=""
for py in python3.12 python3.11 python3.10 python3; do
    if check_command "$py"; then
        VER=$($py -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
        MAJOR="${VER%%.*}"
        MINOR="${VER##*.}"
        if [[ "$MAJOR" -ge 3 && "$MINOR" -ge 10 ]]; then
            PYTHON_BIN="$py"
            info "Using Python: $py ($VER)"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    error "Python 3.10+ not found. Please install it first:"
    error "  sudo apt install python3.11"
    exit 1
fi

success "Python OK: $($PYTHON_BIN --version)"

# ─── Step 3: Virtual environment ───────────────────────────────────────────
step "Step 3/6 — Python virtual environment"

VENV_DIR="$SCRIPT_DIR/.venv"

if [ "$SKIP_VENV" = true ]; then
    warn "Skipping virtual environment (--no-venv). Using system Python."
    PIP="$PYTHON_BIN -m pip"
    PYTHON="$PYTHON_BIN"
else
    if [ -d "$VENV_DIR" ]; then
        warn "Virtual environment already exists at .venv — reusing it"
    else
        info "Creating virtual environment at .venv…"
        $PYTHON_BIN -m venv "$VENV_DIR"
        success "Virtual environment created"
    fi
    PYTHON="$VENV_DIR/bin/python"
    PIP="$VENV_DIR/bin/pip"
    info "Using: $PYTHON"
fi

# ─── Step 4: Python dependencies ───────────────────────────────────────────
step "Step 4/6 — Python dependencies"

info "Upgrading pip…"
$PIP install --upgrade pip --quiet

if [ "$RPI_MODE" = true ]; then
    info "RPi mode: skipping pip PySide6 (using system package)"
    # Install python-mpv only
    info "Installing python-mpv…"
    $PIP install "python-mpv>=1.0.0" --quiet
    # Link system PySide6 into venv if using venv
    if [ "$SKIP_VENV" = false ] && python3 -c "import PySide6" 2>/dev/null; then
        info "Linking system PySide6 into venv…"
        PYSIDE6_SITE=$(python3 -c "import PySide6, os; print(os.path.dirname(PySide6.__file__))")
        VENV_SITE=$($PYTHON -c "import site; print(site.getsitepackages()[0])")
        if [ -d "$PYSIDE6_SITE" ] && [ -d "$VENV_SITE" ]; then
            ln -sf "$PYSIDE6_SITE" "$VENV_SITE/PySide6" 2>/dev/null || \
                warn "Could not link PySide6 — will try pip install"
        fi
    fi
    # Verify PySide6 available; if not, install via pip
    if ! $PYTHON -c "import PySide6" 2>/dev/null; then
        warn "System PySide6 not linkable, installing via pip (this may take a while on RPi)…"
        $PIP install "PySide6>=6.5.0" --quiet
    fi
else
    info "Installing Python packages from requirements.txt…"
    $PIP install -r "$SCRIPT_DIR/requirements.txt" --quiet
fi

success "Python dependencies installed"

# ─── Step 5: Verify installations ──────────────────────────────────────────
step "Step 5/6 — Verifying installations"

ERRORS=0

verify() {
    local name="$1"
    local cmd="$2"
    if eval "$cmd" &>/dev/null; then
        success "$name OK"
    else
        error "$name FAILED — $cmd"
        ERRORS=$((ERRORS + 1))
    fi
}

verify "ffmpeg"       "ffmpeg -version"
verify "ffprobe"      "ffprobe -version"
verify "libmpv"       "find /usr/lib /lib /usr/local/lib -name 'libmpv.so*' 2>/dev/null | grep -q libmpv"
verify "PySide6"      "$PYTHON -c 'import PySide6'"
verify "python-mpv"   "$PYTHON -c 'import mpv'"

if [ $ERRORS -gt 0 ]; then
    error "$ERRORS verification(s) failed. Check output above."
    exit 1
fi

# ─── Step 6: Project directories ───────────────────────────────────────────
step "Step 6/6 — Finalizing project structure"

mkdir -p "$SCRIPT_DIR/logs"
mkdir -p "$SCRIPT_DIR/config"
mkdir -p "$SCRIPT_DIR/assets"

# Generate a default black background image for audio-only if ImageMagick available
if check_command convert; then
    if [ ! -f "$SCRIPT_DIR/assets/audio_background.png" ]; then
        convert -size 1280x720 xc:black "$SCRIPT_DIR/assets/audio_background.png" 2>/dev/null && \
            info "Generated default audio background: assets/audio_background.png"
    fi
fi

# Write default settings.json only if it doesn't exist
if [ ! -f "$SCRIPT_DIR/config/settings.json" ]; then
    cat > "$SCRIPT_DIR/config/settings.json" << 'EOF'
{
  "rtmp_url": "rtmp://",
  "rtmp_stream_key": "",
  "video_width": 1280,
  "video_height": 720,
  "video_fps": 30,
  "video_bitrate": "2500k",
  "audio_bitrate": "128k",
  "video_codec": "libx264",
  "audio_codec": "aac",
  "x264_preset": "veryfast",
  "lightweight_mode": false,
  "preview_enabled": true,
  "volume": 80,
  "muted": false
}
EOF
    info "Created default config/settings.json"
fi

# Apply RPi defaults to settings.json if RPi mode
if [ "$RPI_MODE" = true ]; then
    python3 - << 'PYEOF'
import json, os
path = os.path.join(os.path.dirname(os.path.abspath(__file__)) if '__file__' in dir() else '.', 'config/settings.json')
with open(path) as f:
    data = json.load(f)
data.update({"lightweight_mode": True, "video_fps": 25, "video_bitrate": "1500k", "x264_preset": "ultrafast"})
with open(path, 'w') as f:
    json.dump(data, f, indent=2)
PYEOF
    info "Applied Raspberry Pi defaults to config/settings.json"
fi

success "Project structure ready"

# ─── Summary ───────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}${GREEN}╔═══════════════════════════════════════════╗"
echo    "║   Installation complete! Ready to run.    ║"
echo -e "╚═══════════════════════════════════════════╝${RESET}"
echo ""
echo -e "  Run the application:"
if [ "$SKIP_VENV" = false ]; then
    echo -e "    ${CYAN}./run.sh${RESET}"
    echo -e "    ${CYAN}# or manually:${RESET}"
    echo -e "    ${CYAN}source .venv/bin/activate && python app.py${RESET}"
else
    echo -e "    ${CYAN}python app.py${RESET}"
fi
echo ""
if [ "$RPI_MODE" = true ]; then
    echo -e "  ${YELLOW}RPi tip:${RESET} if preview is blank, try:"
    echo -e "    ${CYAN}QT_QPA_PLATFORM=xcb ./run.sh${RESET}"
fi
echo ""
