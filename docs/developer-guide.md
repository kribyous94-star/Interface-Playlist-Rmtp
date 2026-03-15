# Guide développeur — Playlist RTMP

## Mise en place de l'environnement de développement

```bash
git clone <repo>
cd Interface-Playlist-Rmtp

# Installation complète avec venv
./install.sh

# Activation du venv
source .venv/bin/activate

# Lancement en mode debug
./run.sh --debug
```

---

## Conventions de code

### Style général

- **Python 3.11+** avec annotations de type (`from __future__ import annotations`)
- Pas de linters imposés en V1, mais PEP 8 est la référence
- Docstrings en anglais, commentaires en français acceptés
- `logger = logging.getLogger(__name__)` dans chaque module

### Nommage

| Élément | Convention | Exemple |
|---------|------------|---------|
| Classes | PascalCase | `PlaybackController` |
| Méthodes publiques | snake_case | `play_item_at` |
| Méthodes internes | `_snake_case` | `_load_and_play` |
| Signaux Qt | snake_case | `media_started` |
| Constantes | SCREAMING_SNAKE | `MAX_LOG_LINES` |
| Fichiers | snake_case | `stream_controller.py` |

### Signaux Qt

- Tous les signaux sont définis sur la classe qui les émet
- Les callbacks venant de threads externes (mpv, subprocess) **ne doivent pas** manipuler des widgets directement
- Utiliser des signaux Qt pour traverser les frontières de thread

```python
# ✓ Correct : émettre un signal depuis un thread externe
self.media_finished.emit(media_id)

# ✗ Incorrect : modifier un widget depuis un thread externe
self._label.setText("Done")  # crash ou UB
```

---

## Ajouter un nouveau type de source média

### 1. Étendre `MediaType`

```python
# src/models/media_item.py
class MediaType(Enum):
    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"   # nouveau
    UNKNOWN = "unknown"
```

### 2. Mettre à jour `MediaProbeService`

```python
# src/services/media_probe.py — dans _parse_ffprobe()
if has_video:
    media_type = MediaType.VIDEO
elif has_audio:
    media_type = MediaType.AUDIO
elif has_image:  # logique à définir
    media_type = MediaType.IMAGE
```

### 3. Adapter `StreamController`

```python
# src/services/stream_controller.py — dans _build_ffmpeg_cmd()
if item.media_type == MediaType.IMAGE:
    return self._build_image_cmd(item.path, rtmp_target, ...)
```

---

## Ajouter un nouveau paramètre de configuration

### 1. Déclarer le défaut dans `SettingsManager`

```python
# src/services/settings_manager.py
DEFAULTS: dict[str, Any] = {
    ...
    "ma_nouvelle_option": False,   # ajouter ici
}
```

### 2. Utiliser depuis n'importe quel composant

```python
settings.get("ma_nouvelle_option", False)
settings.set("ma_nouvelle_option", True)
settings.save()
```

### 3. Exposer dans l'UI si nécessaire

Ajouter un widget dans `StreamSettingsWidget` ou `MainWindow`, connecté via signal `settings_changed`.

---

## Ajouter un nouveau signal applicatif

### 1. Déclarer dans `AppController`

```python
# src/core/app_controller.py
class AppController(QObject):
    thumbnail_ready = Signal(str, object)  # media_id, QPixmap
```

### 2. Émettre depuis le bon service

```python
# depuis un service ou probe
self.thumbnail_ready.emit(media_id, pixmap)
```

### 3. Connecter dans `MainWindow`

```python
# src/ui/main_window.py — dans _connect_signals()
ctrl.thumbnail_ready.connect(self._on_thumbnail_ready)
```

---

## Modifier le comportement de transition

Toutes les règles métier sont dans `AppController`.
Les transitions d'état sont dans `state_machine.py`.

### Exemple : changer le seuil "retour au début" de 3s à 5s

```python
# src/core/app_controller.py
def previous_item(self) -> None:
    pos = self.playback.position
    if pos > 5.0 and ...:  # changer 3.0 → 5.0
```

### Exemple : autoriser une nouvelle transition d'état

```python
# src/core/state_machine.py
PLAYBACK_TRANSITIONS: dict[PlaybackState, set[PlaybackState]] = {
    PlaybackState.PAUSED: {
        PlaybackState.PLAYING,
        PlaybackState.STOPPED,
        PlaybackState.LOADING,
        PlaybackState.ENDED,   # nouvelle transition autorisée
    },
    ...
}
```

---

## Modifier la commande FFmpeg

Toute la construction de commande est dans `StreamController._build_ffmpeg_cmd()`.

### Exemple : ajouter un watermark texte

```python
def _build_ffmpeg_cmd(self, item, rtmp_target):
    ...
    # Modifier le paramètre -vf
    vf = (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
        f"drawtext=text='MON STREAM':fontcolor=white:fontsize=24:x=10:y=10"
    )
    cmd = ["ffmpeg", "-re", "-i", path, "-vf", vf, ...]
```

### Exemple : utiliser l'encodage hardware NVENC

```python
# src/services/settings_manager.py — dans encoding_params()
# Ou directement dans _build_ffmpeg_cmd
"-c:v", "h264_nvenc",
"-preset", "p4",       # NVENC preset
"-b:v", vb,
```

---

## Architecture de test (recommandée pour V2)

```
tests/
├── unit/
│   ├── test_state_machine.py    # Transitions autorisées/interdites
│   ├── test_playlist_model.py   # Mutations, current_index, history
│   ├── test_media_item.py       # duration_str, is_audio_only
│   └── test_settings_manager.py # Load/save/defaults
├── integration/
│   ├── test_process_runner.py   # Lance un vrai processus (echo/sleep)
│   └── test_media_probe.py      # ffprobe sur fichiers tests réels
└── fixtures/
    ├── sample.mp4               # Fichier test minimal
    └── sample.mp3
```

### Exemple de test unitaire (state machine)

```python
# tests/unit/test_state_machine.py
from src.core.state_machine import PlaybackState, PlaybackStateMachine

def test_idle_to_loading():
    sm = PlaybackStateMachine()
    assert sm.state == PlaybackState.IDLE
    ok = sm.transition(PlaybackState.LOADING)
    assert ok is True
    assert sm.state == PlaybackState.LOADING

def test_forbidden_transition_idle_to_playing():
    sm = PlaybackStateMachine()
    ok = sm.transition(PlaybackState.PLAYING)
    assert ok is False
    assert sm.state == PlaybackState.IDLE  # unchanged
```

---

## Debugging

### Logs détaillés

```bash
./run.sh --debug
# ou
PLAYLIST_RTMP_DEBUG=1 python app.py
```

Le niveau DEBUG inclut :
- Toutes les transitions d'état (playback + stream)
- Les commandes FFmpeg complètes (visible dans `logs/app.log`)
- Les résultats de probe ffprobe
- Les callbacks mpv

### Voir la commande FFmpeg générée

Les lignes FFmpeg apparaissent dans les logs panel sous `[ffmpeg]`.
Pour voir la commande exacte, activez le debug et cherchez dans `logs/app.log` :

```
[DEBUG] ProcessRunner: launching ffmpeg
```

### Tester FFmpeg manuellement

Copiez la commande des logs et lancez-la dans un terminal pour voir la sortie brute :

```bash
ffmpeg -re -i /chemin/fichier.mp4 \
  -vf "scale=1280:720:..." \
  -c:v libx264 -preset veryfast -b:v 2500k \
  -c:a aac -b:a 128k \
  -f flv rtmp://...
```

### Tester sans serveur RTMP

Utilisez un serveur de test local avec nginx-rtmp ou mediamtx :

```bash
# mediamtx (recommandé — binaire unique)
wget https://github.com/bluenviron/mediamtx/releases/latest/download/mediamtx_linux_amd64.tar.gz
tar xf mediamtx_*.tar.gz
./mediamtx &

# URL dans l'app : rtmp://127.0.0.1:1935/live
# Clé : test
```

---

## Points d'extension V2

### Transitions sans coupure (gapless)

Remplacer ProcessRunner direct par un pipeline FFmpeg concat :

```python
# Approche named pipe
pipe = "/tmp/playlist_rtmp.pipe"
os.mkfifo(pipe)

# Process 1 : écrit dans le pipe (concat des fichiers)
writer = subprocess.Popen(["ffmpeg", "-f", "concat", "-i", "playlist.txt", "-", "-f", "mpegts", pipe])

# Process 2 : lit le pipe et stream vers RTMP
streamer = subprocess.Popen(["ffmpeg", "-re", "-i", pipe, "-c", "copy", "-f", "flv", rtmp_url])
```

### Backend GStreamer

Créer `src/infrastructure/gstreamer_runner.py` avec la même interface que `ProcessRunner`
et une pipeline GStreamer pour la sortie RTMP via `rtmpsink`.

### Encodage hardware RPi

```python
# Dans settings_manager.py — profil rpi
"rpi_video_codec": "h264_v4l2m2m",  # encodeur HW RPi
"rpi_x264_preset": "",               # pas de preset sur HW
```

Avec détection automatique de disponibilité :

```python
def detect_hw_encoder():
    result = subprocess.run(["ffmpeg", "-encoders"], capture_output=True, text=True)
    if "h264_v4l2m2m" in result.stdout:
        return "h264_v4l2m2m"
    if "h264_nvenc" in result.stdout:
        return "h264_nvenc"
    if "h264_vaapi" in result.stdout:
        return "h264_vaapi"
    return "libx264"
```
