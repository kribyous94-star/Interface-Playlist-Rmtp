# Architecture — Playlist RTMP

## Vue d'ensemble

L'application est structurée en quatre couches strictement séparées, sans dépendances inversées.

```
┌─────────────────────────────────────────────────────────────┐
│                        UI Layer                              │
│   MainWindow  PlaylistWidget  TransportControls  Preview    │
│   StreamSettingsWidget  LogPanelWidget                      │
├─────────────────────────────────────────────────────────────┤
│                     Core / Domain Layer                      │
│   AppController  PlaybackStateMachine  StreamStateMachine   │
├─────────────────────────────────────────────────────────────┤
│                     Service Layer                            │
│   PlaybackController  StreamController  MediaProbeService   │
│   SettingsManager                                           │
├─────────────────────────────────────────────────────────────┤
│                   Infrastructure Layer                       │
│   ProcessRunner  LogManager  Models (MediaItem, Playlist)   │
└─────────────────────────────────────────────────────────────┘
```

**Règle fondamentale :** les dépendances ne vont que vers le bas.
L'UI ne connaît pas les services. Les services ne connaissent pas l'UI.
Tout communique via **signaux Qt**.

---

## Classes et responsabilités

### Core Layer

#### `AppController` (`src/core/app_controller.py`)
- Orchestrateur principal
- Reçoit les actions utilisateur (via signaux UI)
- Coordonne `PlaylistModel`, `PlaybackController`, `StreamController`
- Gère les règles métier (auto-advance, suppression item courant, restart stream)
- N'a aucune logique d'affichage

**Dépendances :** PlaylistModel, PlaybackController, StreamController, MediaProbeService, SettingsManager

**Signaux émis :**
```
playback_state_changed(PlaybackState)
stream_state_changed(StreamState)
current_item_changed(Optional[MediaItem])
position_changed(float)
duration_changed(float)
stream_progress(float, str)
stream_log(str)
error_message(str)
```

#### `PlaybackStateMachine` (`src/core/state_machine.py`)
- Garde les transitions de la lecture
- Refuse les transitions illégales (log warning)
- Émet `state_changed(PlaybackState)` à chaque transition valide

#### `StreamStateMachine` (`src/core/state_machine.py`)
- Idem pour le streaming
- Émet `state_changed(StreamState)`

---

### Model Layer

#### `MediaItem` (`src/models/media_item.py`)
```python
@dataclass
class MediaItem:
    media_id: str        # UUID unique
    path: Path           # chemin absolu
    name: str            # nom de fichier
    media_type: MediaType  # VIDEO / AUDIO / UNKNOWN
    duration: float | None
    status: MediaStatus  # QUEUED / CURRENT / PLAYED / SKIPPED / ERROR
    metadata: dict       # title, artist, codec, fps, width, height…
```

#### `PlaylistModel` (`src/models/playlist.py`)
- Hérite de `QAbstractListModel` → compatible avec `QListView` sans code de refresh manuel
- Mutations : `add_item`, `add_items`, `remove_item`, `remove_items`, `clear`, `move_item`
- Gestion de l'index courant avec historique pour `previous`
- Statut par item mis à jour automatiquement
- Signaux : `playlist_changed()`, `current_index_changed(int)`

---

### Service Layer

#### `PlaybackController` (`src/services/playback_controller.py`)
- Wraps `python-mpv` (libmpv)
- Crée l'instance mpv avec `wid=<native_window_id>` pour l'embed dans Qt
- Écoute les événements mpv (`start-file`, `end-file`, `error`) sur le thread mpv
- Re-émet comme signaux Qt (thread-safe)
- `QTimer` à 500ms pour polling position (évite les race conditions d'observe_property)

**Mode léger (RPi) :** `vo=x11`, `hwdec=no` — réduit significativement la charge GPU/CPU

#### `StreamController` (`src/services/stream_controller.py`)
- Construit la commande FFmpeg selon le profil d'encodage actif
- Lance FFmpeg via `ProcessRunner`
- Parse stderr en temps réel : détecte connexion, erreurs, FPS courant
- Gère le fallback audio-only : image fixe en boucle ou écran noir (`lavfi`)
- Transitions de `StreamStateMachine` sur les événements processus

#### `MediaProbeService` (`src/services/media_probe.py`)
- Lance `ffprobe -print_format json` dans un `QRunnable` (thread pool Qt)
- Extrait : durée, type, codec vidéo, résolution, FPS, tags (titre, artiste)
- Résultat livré via signal `probe_done(ProbeResult)` sur le thread Qt

#### `SettingsManager` (`src/services/settings_manager.py`)
- Lecture/écriture JSON synchrone
- Valeurs par défaut intégrées
- Deux profils : `desktop` et `rpi` (prefix `rpi_` dans les clés)
- `encoding_params()` retourne le profil actif sans logique if/else dans les appelants

---

### Infrastructure Layer

#### `ProcessRunner` (`src/infrastructure/process_runner.py`)
- `subprocess.Popen` avec `preexec_fn=os.setsid` (groupe de processus propre)
- Threads daemon pour lecture non-bloquante de stdout/stderr
- Thread waiter pour détecter la fin du processus
- Arrêt propre : `SIGTERM` → wait 3s → `SIGKILL` si timeout
- Callbacks : `on_stdout_line`, `on_stderr_line`, `on_exit`

**Pourquoi subprocess et non QProcess ?**
- `ProcessRunner` est dans la couche infrastructure, indépendant de Qt
- Testable sans QApplication
- `os.setsid` + `os.killpg` donne un contrôle précis sur le groupe de processus
- `QProcess` aurait couplé l'infrastructure à Qt inutilement

#### `LogManager` (`src/infrastructure/log_manager.py`)
- Configure le logger racine Python une seule fois au démarrage
- Handler console + handler fichier rotatif (5MB × 3)
- Handler Qt bridge : transfère les records de logging vers un signal Qt
- `_QtLogBridge` singleton — évite les doublons de handlers lors des hot-reloads

---

### UI Layer

#### `MainWindow` (`src/ui/main_window.py`)
- `QMainWindow` avec layout splitter horizontal 3 colonnes
- Rôle : connecter les signaux AppController ↔ widgets
- Aucune logique métier
- Gestion du cycle de vie (showEvent → passe winId à PlaybackController, closeEvent → shutdown)

#### `PlaylistWidget` (`src/ui/playlist_widget.py`)
- `QListView` + `_PlaylistDelegate` personnalisé
- Delegate : indicateur couleur statut + nom + durée en colonnes
- Drag-and-drop interne (réordonnancement) + drop de fichiers depuis l'OS
- Menu contextuel : play, remove, clear

#### `PreviewWidget` (`src/ui/preview_widget.py`)
- `QStackedWidget` : frame native mpv (index 0) ou label info (index 1)
- `_VideoFrame` : surface native avec fond noir, expose `winId()`
- Overlay nom du média en bas gauche (semi-transparent)
- Bascule transparente entre les deux modes

#### `TransportControlsWidget` (`src/ui/transport_controls.py`)
- Barre transport pure UI : 0 logique métier
- Seek slider avec flag `_seeking` pour éviter les rafales de `seek_requested`
- Volume slider + bouton mute toggle
- Met à jour ses propres états visuels selon `PlaybackState`

---

## Flux de données — exemple complet

### Scénario : double-clic sur un item de la playlist

```
User: double-clic item[2]
  │
  ▼
PlaylistWidget.doubleClicked → emit play_requested(2)
  │
  ▼
MainWindow (slot) → AppController.play_item_at(2)
  │
  ▼
AppController:
  1. playback.stop()
  2. playlist.set_current_index(2)   ← émet current_index_changed(2)
  │
  ▼
AppController._on_current_index_changed(2):
  1. emit current_item_changed(item)  → MainWindow._on_current_item → preview.set_current_name
  2. _load_and_play(item)
       playback_sm.transition(LOADING)  → emit playback_state_changed(LOADING)
       playback.play(id, path, vol)     → mpv.play(path)
  │
  ▼
[mpv event thread] MPV_EVENT_START_FILE
  → PlaybackController.media_started.emit(media_id)
  │
  ▼
AppController._on_media_started:
  playback_sm.transition(PLAYING)  → emit playback_state_changed(PLAYING)
  │
  ▼
MainWindow._on_playback_state(PLAYING):
  transport.update_playback_state(PLAYING)  → btn_play.setText("⏸")
  status_bar label → "▶ PLAYING"
```

---

## Machine à états — transitions complètes

### Playback

```
              add item + play
IDLE ─────────────────────────► LOADING
  ▲                                │ media_started()
  │                                ▼
  │                            PLAYING ◄──── resume()
  │                              │  └──── pause() ──► PAUSED
  │                              │
  │             stop()           ├─── stop() ──────► STOPPED ──► IDLE
  │       ◄────────────────────  │
  │                              ├─── media_finished() ──► ENDED ──┐
  │                              │                                  │ has_next?
  │                              └─── media_error() ──► ERROR ──►──┤
  │                                                                  │ yes: LOADING
  └──────────────────────────────────────────────────────────────────┘ no:  IDLE
```

### Stream

```
DISCONNECTED ──start_stream()──► CONNECTING
                                    │ frame= detected
                                    ▼
                               STREAMING ──stop_stream()──► STOPPING
                                    │                           │
                                    │ ffmpeg exit ≠ 0           │ ffmpeg exit
                                    ▼                           ▼
                                 ERROR                    DISCONNECTED
                                    │
                                    └──► DISCONNECTED (manual)
```

### Transitions interdites (exemples)

| De | Vers | Raison |
|----|------|--------|
| IDLE | PLAYING | Impossible de jouer sans passer par LOADING |
| PLAYING | LOADING (direct) | Autorisé seulement — permet skip immédiat |
| PAUSED | ENDED | La fin naturelle n'est pas possible en pause |
| STREAMING | CONNECTING | Déjà connecté |
| DISCONNECTED | STREAMING | Doit passer par CONNECTING d'abord |

---

## Diagramme de dépendances

```
app.py
  └── MainWindow
        ├── AppController ──────────────────────────────────┐
        │     ├── PlaylistModel (QAbstractListModel)        │
        │     ├── PlaybackController (mpv)                  │
        │     ├── StreamController (FFmpeg)                 │
        │     ├── MediaProbeService (ffprobe)               │
        │     ├── SettingsManager (JSON)                    │
        │     ├── PlaybackStateMachine                      │
        │     └── StreamStateMachine                        │
        ├── PlaylistWidget ── PlaylistModel ◄───────────────┘
        ├── PreviewWidget
        ├── TransportControlsWidget
        ├── StreamSettingsWidget ── SettingsManager
        └── LogPanelWidget ── LogManager (Qt bridge)
```

---

## Choix de conception — justifications

### subprocess + threads vs QProcess

`ProcessRunner` utilise `subprocess.Popen` avec threads daemon, pas `QProcess`, parce que :
- `ProcessRunner` est dans la couche infrastructure, sans dépendance Qt
- `os.setsid()` crée un groupe de processus → `os.killpg()` tue FFmpeg **et ses enfants** proprement
- Les threads daemon ne bloquent pas l'arrêt de l'application
- Plus facile à tester unitairement (pas besoin de QApplication)

### mpv pour preview, FFmpeg pour stream

Les deux processus lisent le même fichier indépendamment :
- **Avantage :** simplicité maximale, 0 pipe vidéo entre processus
- **Inconvénient V1 :** désynchronisation légère (~0.5s), et seek en preview ne déplace pas le stream
- **V2 :** pipeline GStreamer ou named pipe Unix pour alimenter les deux sorties depuis un seul demuxer

### QAbstractListModel pour la playlist

Au lieu d'un simple `QStringListModel` ou d'une `QListWidget`, `PlaylistModel` implémente `QAbstractListModel` :
- Toutes les mutations passent par `beginInsertRows/endInsertRows` → rafraîchissement automatique de la vue
- Délégué personnalisé accessible via `MEDIA_ITEM_ROLE`
- Extensible : peut servir de modèle pour une vue tableau (QTableView) en V2 sans changer le modèle
