# Playlist RTMP

A desktop application for managing a dynamic media playlist and streaming to RTMP,
built with Python 3.11+, PySide6, mpv, and FFmpeg.

---

## Documentation

| Fichier | Contenu |
|---------|---------|
| [docs/architecture.md](docs/architecture.md) | Architecture détaillée, classes, flux de données, choix techniques |
| [docs/user-guide.md](docs/user-guide.md) | Guide utilisateur complet (interface, stream, playlist) |
| [docs/developer-guide.md](docs/developer-guide.md) | Guide développeur, conventions, extensions, debugging |
| [docs/raspberry-pi.md](docs/raspberry-pi.md) | Installation et optimisation Raspberry Pi |
| [docs/state-machine.md](docs/state-machine.md) | Référence complète de la machine à états |

---

## Architecture Summary

### Stack chosen

| Component | Technology | Why |
|-----------|------------|-----|
| UI | PySide6 | Mature Qt bindings, signals/slots, no GIL issues |
| Local preview | python-mpv (libmpv) | Native embedding in Qt widget, hardware-accelerated, handles any format |
| RTMP streaming | FFmpeg subprocess | Gold standard for RTMP, full codec control, audio-only fallback via lavfi |
| Process management | subprocess + threads | Independent of Qt, testable, avoids Qt pipe limitations |
| Config | JSON | Simple, human-readable, zero dependencies |

### Why FFmpeg over GStreamer for streaming?

- FFmpeg has better RTMP/FLV support out of the box
- simpler CLI argument model for reencoding
- more predictable stderr parsing
- GStreamer is preferred for complex pipeline graphs (V2 candidate for gapless transitions)

### Why mpv over VLC/GStreamer for preview?

- python-mpv provides direct libmpv bindings (no subprocess)
- native wid embedding is well-tested on Linux/X11/Wayland
- handles virtually any codec transparently
- lightweight on Raspberry Pi with `vo=x11` + `hwdec=no`

---

## Project Structure

```
Interface-Playlist-Rmtp/
├── app.py                          Entry point, boot sequence
├── requirements.txt
├── README.md
├── assets/                         Static assets (background images, icons)
├── config/
│   └── settings.json               Persisted user settings (auto-created)
├── logs/
│   └── app.log                     Rotating log file (auto-created)
└── src/
    ├── core/
    │   ├── state_machine.py        PlaybackStateMachine, StreamStateMachine
    │   └── app_controller.py       Main orchestrator (no UI logic)
    ├── models/
    │   ├── media_item.py           MediaItem dataclass (id, path, type, status)
    │   └── playlist.py             PlaylistModel (QAbstractListModel)
    ├── services/
    │   ├── playback_controller.py  mpv wrapper, Qt signals
    │   ├── stream_controller.py    FFmpeg RTMP wrapper, Qt signals
    │   ├── media_probe.py          ffprobe async service
    │   └── settings_manager.py     JSON config with defaults
    ├── infrastructure/
    │   ├── process_runner.py       subprocess + thread management
    │   └── log_manager.py          logging setup + Qt bridge signal
    ├── ui/
    │   ├── main_window.py          QMainWindow, layout, signal wiring
    │   ├── playlist_widget.py      QListView + custom delegate
    │   ├── transport_controls.py   Play/Pause/Stop/Next/Prev + seek bar
    │   ├── preview_widget.py       mpv embed frame + lightweight fallback
    │   ├── stream_settings_widget.py RTMP config + start/stop
    │   └── log_panel_widget.py     Colored log viewer
    └── utils/
        └── helpers.py              Format helpers, extension filter
```

---

## State Machine

### Playback States

```
IDLE ──────────────────────────────────────────────────────┐
  │ set_current_index()                                      │
  ▼                                                          │
LOADING ──── error ──► ERROR ──── advance ──► LOADING       │
  │                       │                                  │
  │ media_started()        └──────────────────────────────── ┘
  ▼
PLAYING ◄──── resume() ──── PAUSED
  │  └──── pause() ──────────►│
  │
  ├── media_finished() ──► ENDED ──► LOADING (auto-advance) or IDLE
  ├── stop() ────────────► STOPPED ──► IDLE
  └── media_error() ─────► ERROR ──► LOADING (auto-advance) or IDLE
```

### Stream States

```
DISCONNECTED ──► CONNECTING ──► STREAMING ──► STOPPING ──► DISCONNECTED
                    │                             ▲
                    └──── error ──► ERROR ────────┘
                                     │
                                     └──► DISCONNECTED (manual reset)
```

### Key behavioral rules

| Trigger | Behavior |
|---------|----------|
| Media ends naturally | auto-advance to next item |
| Playlist exhausted | state → IDLE, stream stays connected |
| Media error | log error, set item status=ERROR, advance to next |
| Current item deleted | stop playback, advance or go IDLE |
| Next clicked during LOADING | queued — advance after load completes |
| Previous: position > 3s | seek to 0:00 of current item |
| Previous: position ≤ 3s | jump to previous item in history |
| Pause during stream | local pause (mpv pauses), stream gets frozen frame via FFmpeg |
| Empty playlist + active stream | stream stays connected (FFmpeg process running) |

---

## Ubuntu Installation

### System dependencies

```bash
# Base packages
sudo apt update
sudo apt install -y \
    python3.11 python3.11-venv python3-pip \
    ffmpeg \
    libmpv-dev libmpv2 \
    python3-pyside6 \
    libgl1-mesa-glx libgles2

# Verify tools
ffmpeg -version
ffprobe -version
mpv --version
```

### Python virtual environment

```bash
cd Interface-Playlist-Rmtp
python3.11 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### Run the application

```bash
source .venv/bin/activate
python app.py
```

---

## Raspberry Pi Notes

### Tested configuration
- Raspberry Pi 4 / 5, Ubuntu 22.04 or Raspberry Pi OS (64-bit)
- Python 3.11
- libmpv from apt

### Installation on RPi

```bash
sudo apt install -y ffmpeg libmpv-dev libmpv2 python3-pip python3-venv
# PySide6 on RPi: use the system package or build from pip (takes time)
sudo apt install -y python3-pyside6  # preferred on RPi
pip install python-mpv
```

### Activating lightweight mode

In the Stream Settings panel, check **"Lightweight mode"** or set in config:

```json
{
  "lightweight_mode": true,
  "preview_enabled": true
}
```

#### Standard mode vs Lightweight mode

| Feature | Desktop | Lightweight (RPi) |
|---------|---------|-------------------|
| Preview | mpv `vo=gpu`, `hwdec=auto-safe` | mpv `vo=x11`, `hwdec=no` |
| Stream FPS | 30 | 25 |
| Video bitrate | 2500k | 1500k |
| Audio bitrate | 128k | 96k |
| x264 preset | veryfast | ultrafast |
| Position poll | 500ms | 500ms |

#### Known RPi limits
- Preview rendering at 720p30 may stutter on RPi 3; use lightweight mode
- FFmpeg encoding at 1500k with ultrafast preset: ~30% CPU on RPi 4
- PySide6 from pip can take 10-20 min to install on RPi; use apt package if available

---

## Encoding Profiles

### Desktop profile (default)
```
Resolution:    1280×720
FPS:           30
Video codec:   libx264, preset veryfast
Video bitrate: 2500k
Audio codec:   aac
Audio bitrate: 128k
Pixel format:  yuv420p
```

### Raspberry Pi profile
```
Resolution:    1280×720
FPS:           25
Video codec:   libx264, preset ultrafast
Video bitrate: 1500k
Audio codec:   aac
Audio bitrate: 96k
Pixel format:  yuv420p
```

### Audio-only handling
When a media item has no video stream, FFmpeg generates a video track:
1. If `audio_background_image` is set: loops the image as video background
2. Fallback: generates a black screen via `ffmpeg -f lavfi -i color=c=black`

---

## V1 Known Limitations

1. **Stream gap on item transition** (~1-2s): each item starts a new FFmpeg process. The RTMP connection briefly drops. Acceptable for V1.
2. **No true preview/stream sync**: mpv and FFmpeg read the same file independently. They start within ~0.5s of each other.
3. **No hardware encoding on RPi**: libx264 is software. For better RPi performance, V2 should use `h264_v4l2m2m` encoder.
4. **No playlist persistence**: the playlist is not saved between sessions (settings are, but not the file list).
5. **No seek during streaming**: seeking in mpv preview does not affect the stream position.
6. **Wayland preview**: mpv wid embedding works best on X11. On Wayland, set `QT_QPA_PLATFORM=xcb` before launching.
7. **python-mpv version**: requires libmpv >= 0.35 on the system.

---

## V2 Roadmap

1. **Gapless streaming**: use FFmpeg concat demuxer or named pipe for continuous RTMP output
2. **Hardware encoding**: `h264_v4l2m2m` (RPi), `h264_nvenc` (Nvidia), `h264_vaapi` (Intel/AMD)
3. **Playlist persistence**: save/load playlist to JSON
4. **Thumbnail generation**: ffprobe + QPixmap for item previews
5. **Multiple outputs**: stream to multiple RTMP endpoints simultaneously
6. **GStreamer backend**: optional GStreamer pipeline for more complex transitions
7. **Wayland native**: QWaylandWindow embedding for mpv
8. **Web remote control**: simple FastAPI endpoint to control playlist remotely
9. **Scheduled items**: trigger items at specific times
10. **Stream health monitor**: reconnect on stream drop, configurable retry policy

---

## Keyboard Shortcuts (planned V2)

| Key | Action |
|-----|--------|
| Space | Play / Pause |
| →/← | Seek +5s / -5s |
| N | Next item |
| P | Previous item |
| S | Stop |

---

## Troubleshooting

**Black preview, no video**: check that libmpv is installed (`apt install libmpv2`) and that `python-mpv` version matches.

**FFmpeg not found**: `which ffmpeg` — if not found, `sudo apt install ffmpeg`.

**RTMP connection refused**: verify the server URL is reachable and the stream key is correct. Check logs panel for FFmpeg error lines.

**High CPU on RPi**: enable lightweight mode in Stream Settings.

**Wayland: no video preview**: launch with `QT_QPA_PLATFORM=xcb python app.py`.
