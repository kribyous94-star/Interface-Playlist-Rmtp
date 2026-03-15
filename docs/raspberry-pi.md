# Guide Raspberry Pi — Playlist RTMP

## Configurations testées

| Matériel | OS | Statut |
|----------|----|--------|
| Raspberry Pi 4 (4GB) | Ubuntu 22.04 LTS (aarch64) | ✓ Recommandé |
| Raspberry Pi 4 (4GB) | Raspberry Pi OS 64-bit (Bookworm) | ✓ Supporté |
| Raspberry Pi 5 | Ubuntu 24.04 (aarch64) | ✓ Supporté |
| Raspberry Pi 3 B+ | Ubuntu 22.04 (aarch64) | ⚠ Possible avec mode léger |

---

## Installation sur Raspberry Pi

### Prérequis système

```bash
# Mise à jour système
sudo apt update && sudo apt upgrade -y

# Dépendances système
sudo apt install -y \
    python3 python3-venv python3-pip \
    ffmpeg \
    libmpv-dev libmpv2 \
    libgl1-mesa-glx \
    libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
    libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
    libxkbcommon-x11-0

# PySide6 système (FORTEMENT recommandé sur RPi — évite la compilation pip)
sudo apt install -y python3-pyside6
```

> **Pourquoi le paquet apt pour PySide6 ?**
> `pip install PySide6` compile depuis les sources sur ARM, ce qui peut prendre
> **30 à 90 minutes** sur un RPi 4. Le paquet apt est précompilé.

### Installation du projet

```bash
# Mode RPi optimisé
./install.sh --rpi
```

Le flag `--rpi` :
- Utilise PySide6 système si disponible (évite la recompilation)
- Installe uniquement `python-mpv` via pip
- Applique les paramètres RPi dans `config/settings.json`

### Lancement

```bash
./run.sh --rpi
```

---

## Configuration optimale pour RPi 4

### `config/settings.json` recommandé

```json
{
  "lightweight_mode": true,
  "preview_enabled": true,
  "video_width": 1280,
  "video_height": 720,
  "video_fps": 25,
  "video_bitrate": "1500k",
  "audio_bitrate": "96k",
  "video_codec": "libx264",
  "audio_codec": "aac",
  "x264_preset": "ultrafast",
  "volume": 80,
  "muted": false
}
```

### Variables d'environnement recommandées

Créez un fichier `.env.rpi` ou ajoutez dans votre `.bashrc` :

```bash
# Forcer X11 (meilleure compatibilité mpv sur Wayland/RPi)
export QT_QPA_PLATFORM=xcb

# Désactiver la mise à l'échelle automatique (peut causer des problèmes sur certains écrans RPi)
export QT_AUTO_SCREEN_SCALE_FACTOR=0

# Utiliser le rendu software Qt si GPU OpenGL pose problème
# export QT_QUICK_BACKEND=software  # décommenter si l'UI est bizarre
```

---

## Performances attendues

### RPi 4 (4GB), Ubuntu 22.04, 720p25

| Tâche | CPU (1 core) | Mémoire |
|-------|-------------|---------|
| UI idle | < 2% | ~80MB |
| Lecture locale (mpv, `vo=x11`) | 10-20% | ~120MB |
| Stream FFmpeg 1500k ultrafast | 60-80% | ~50MB |
| Lecture + Stream simultanés | 70-90% | ~170MB |

> Le RPi 4 a 4 cœurs — la charge totale est donc ~25% d'un cœur pour la lecture + ~20% pour le stream (répartis).

### RPi 3 (mode ultra-léger)

Pour RPi 3, réduire encore :
```json
{
  "video_fps": 15,
  "video_bitrate": "800k",
  "audio_bitrate": "64k",
  "x264_preset": "ultrafast",
  "preview_enabled": false
}
```

Lancez avec `./run.sh --rpi --no-preview`.

---

## Encodage hardware (V2 — non inclus en V1)

Le RPi 4/5 dispose d'un encodeur H.264 matériel (`h264_v4l2m2m`) qui réduirait
la charge CPU de ~70% à ~10-15%.

Pour tester manuellement :

```bash
# Vérifier la disponibilité
ffmpeg -encoders 2>&1 | grep v4l2

# Test d'encodage HW
ffmpeg -re -i test.mp4 \
  -c:v h264_v4l2m2m -b:v 1500k \
  -c:a aac -b:a 96k \
  -f flv rtmp://votre-serveur/live/cle
```

Si ça fonctionne, modifiez `settings.json` :
```json
{
  "video_codec": "h264_v4l2m2m",
  "x264_preset": ""
}
```

> **Note :** `h264_v4l2m2m` ne supporte pas les presets x264.
> Le champ `x264_preset` est ignoré quand `video_codec` n'est pas `libx264`.

---

## Problèmes courants sur RPi

### Preview vidéo noire ou non affichée

**Cause :** mpv ne trouve pas de video output compatible.

```bash
# Solution 1 : forcer XCB
QT_QPA_PLATFORM=xcb ./run.sh --rpi

# Solution 2 : vérifier X11 actif
echo $DISPLAY  # doit retourner :0 ou similaire
```

### Interface Qt ne s'affiche pas (erreur "cannot connect to X server")

```bash
# Si vous êtes en SSH sans forwarding X
ssh -X user@raspberrypi
DISPLAY=:0 ./run.sh --rpi

# Ou si vous avez un écran branché
export DISPLAY=:0
./run.sh --rpi
```

### FFmpeg trop lent, frames dropped

Symptôme dans les logs : `frame= 10 fps= 8` (fps trop bas par rapport au target)

Solutions :
1. Réduire le FPS : `"video_fps": 15`
2. Réduire le bitrate : `"video_bitrate": "800k"`
3. Changer le preset : `"x264_preset": "ultrafast"` (déjà le plus rapide pour libx264)
4. Tester l'encodeur HW `h264_v4l2m2m` (voir section ci-dessus)

### `python-mpv` introuvable après installation

```bash
# Vérifier que python-mpv est dans le venv
source .venv/bin/activate
python -c "import mpv; print(mpv.__version__)"

# Si erreur "libmpv not found"
sudo ldconfig
# Puis relancer
```

### PySide6 non trouvé dans le venv (RPi)

```bash
# Vérifier où est PySide6 système
python3 -c "import PySide6; print(PySide6.__file__)"

# Lier manuellement dans le venv
PYSIDE_PATH=$(python3 -c "import PySide6, os; print(os.path.dirname(PySide6.__file__))")
VENV_SITE=$(.venv/bin/python -c "import site; print(site.getsitepackages()[0])")
ln -s "$PYSIDE_PATH" "$VENV_SITE/PySide6"
```

---

## Lancer au démarrage (optionnel)

### Service systemd (mode headless avec VNC/X11)

Créez `/etc/systemd/system/playlist-rtmp.service` :

```ini
[Unit]
Description=Playlist RTMP
After=graphical-session.target
Wants=graphical-session.target

[Service]
Type=simple
User=pi
Environment=DISPLAY=:0
Environment=QT_QPA_PLATFORM=xcb
WorkingDirectory=/home/pi/Interface-Playlist-Rmtp
ExecStart=/home/pi/Interface-Playlist-Rmtp/run.sh --rpi
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable playlist-rtmp
sudo systemctl start playlist-rtmp
sudo systemctl status playlist-rtmp
```

### Script autostart LXDE (Raspberry Pi OS)

Créez `~/.config/autostart/playlist-rtmp.desktop` :

```ini
[Desktop Entry]
Type=Application
Name=Playlist RTMP
Exec=/home/pi/Interface-Playlist-Rmtp/run.sh --rpi
Hidden=false
NoDisplay=false
X-GNOME-Autostart-enabled=true
```
