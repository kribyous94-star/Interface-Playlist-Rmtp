# Guide utilisateur — Playlist RTMP

## Démarrage rapide

### Lancer l'application

```bash
./run.sh
```

À la première ouverture, la fenêtre principale s'affiche avec une playlist vide.

---

## Interface

```
┌──────────────────┬─────────────────────────────┬────────────────────┐
│                  │                             │                    │
│   PLAYLIST       │      PREVIEW                │  STREAM SETTINGS   │
│                  │                             │                    │
│  ● File1.mp4     │  ┌─────────────────────┐   │  Server URL:       │
│  ▶ File2.mkv ◀   │  │                     │   │  Stream Key:       │
│  ● File3.mp3     │  │   Vidéo en cours    │   │  Profile:          │
│  ● File4.mp4     │  │                     │   │  Bitrate:          │
│                  │  └─────────────────────┘   │                    │
│  [+ Add Files]   │  ▶ File2.mkv               │  [▶ Start Stream]  │
│  [Clear]         │                             │  [⏹ Stop Stream]  │
│                  │  ─────────────────────────  │                    │
│                  │  0:45          ████░░  3:20 │  ● Offline         │
│                  │                             │                    │
│                  │  [⏮] [▶] [⏹] [⏭]  🔊──── │                    │
├──────────────────┴─────────────────────────────┴────────────────────┤
│ 2025-01-01 12:00:00 [INFO] Playlist RTMP starting                   │
│ 2025-01-01 12:00:01 [INFO] Playlist: added 'File2.mkv'              │
├─────────────────────────────────────────────────────────────────────┤
│ ▶ PLAYING                                        Stream: ● LIVE     │
└─────────────────────────────────────────────────────────────────────┘
```

### Zones principales

| Zone | Description |
|------|-------------|
| **Playlist** (gauche) | Liste des médias, avec indicateur de statut coloré |
| **Preview** (centre) | Aperçu vidéo local du média en cours |
| **Stream Settings** (droite) | Configuration RTMP et contrôle du stream |
| **Logs** (bas) | Journal de l'application en temps réel |
| **Barre de statut** | État lecture + état stream |

---

## Gestion de la playlist

### Ajouter des fichiers

**Méthode 1 — Bouton :**
Cliquez sur `+ Add Files` → sélectionnez un ou plusieurs fichiers.

**Méthode 2 — Drag & Drop :**
Glissez des fichiers directement depuis votre gestionnaire de fichiers vers la zone playlist.

**Formats supportés :**
- Vidéo : `.mp4`, `.mkv`, `.avi`, `.mov`, `.webm`, `.flv`, `.wmv`
- Audio : `.mp3`, `.flac`, `.wav`, `.ogg`, `.aac`, `.m4a`, `.opus`

### Indicateurs de statut

| Couleur | Statut | Signification |
|---------|--------|---------------|
| Gris ● | QUEUED | En attente de lecture |
| Bleu ▶ | CURRENT | En cours de lecture (texte en gras) |
| Vert ● | PLAYED | Lu avec succès |
| Orange ● | SKIPPED | Passé manuellement |
| Rouge ● | ERROR | Erreur lors de la lecture |

### Réordonner

Glissez-déposez les éléments dans la liste pour les réordonner.

### Supprimer des éléments

- **Un élément :** clic droit → `✕ Remove`
- **Plusieurs éléments :** sélectionnez avec `Ctrl+Clic` ou `Maj+Clic` → clic droit → `✕ Remove`
- **Tout vider :** clic droit → `Clear All` ou bouton `Clear`

### Lancer un élément directement

Double-cliquez sur n'importe quel élément de la playlist pour le lire immédiatement.

---

## Contrôles de lecture

| Bouton | Raccourci | Action |
|--------|-----------|--------|
| ⏮ | — | Précédent (ou retour début si pos > 3s) |
| ▶ / ⏸ | — | Play / Pause |
| ⏹ | — | Stop |
| ⏭ | — | Suivant |
| 🔊 | — | Mute toggle |
| Slider seek | — | Déplacer la position de lecture |
| Slider volume | — | Ajuster le volume (0-100) |

### Comportement "Précédent"

- Si la position actuelle est **> 3 secondes** : revient au début du média en cours
- Si la position est **≤ 3 secondes** : va au média précédent dans l'historique

---

## Configuration du stream RTMP

### Paramètres de connexion

| Champ | Description | Exemple |
|-------|-------------|---------|
| **Server URL** | URL de base du serveur RTMP | `rtmp://live.twitch.tv/live` |
| **Stream Key** | Clé de diffusion (masquée) | `live_xxxxxxxxxxxxx` |

L'URL complète envoyée à FFmpeg sera : `{URL}/{Key}`

### Exemples d'URLs courantes

| Service | URL serveur |
|---------|-------------|
| Twitch | `rtmp://live.twitch.tv/live` |
| YouTube Live | `rtmp://a.rtmp.youtube.com/live2` |
| Facebook Live | `rtmps://live-api-s.facebook.com:443/rtmp/` |
| OBS Studio relay | `rtmp://localhost:1935/live` |
| nginx-rtmp local | `rtmp://127.0.0.1:1935/app` |

### Profils d'encodage

**Desktop (défaut)**
```
Résolution : 1280×720
FPS        : 30
Codec vidéo : libx264 (preset veryfast)
Bitrate vidéo : 2500k
Codec audio : aac
Bitrate audio : 128k
```

**Raspberry Pi**
```
Résolution : 1280×720
FPS        : 25
Codec vidéo : libx264 (preset ultrafast)
Bitrate vidéo : 1500k
Codec audio : aac
Bitrate audio : 96k
```

### Démarrer / Arrêter le stream

1. Configurez l'URL et la clé de stream
2. Choisissez le profil d'encodage
3. Cliquez `▶ Start Stream`

L'indicateur passe de `● Offline` → `● Connecting…` → `● Live`

Pour arrêter : cliquez `⏹ Stop Stream`

### Image de fond pour fichiers audio

Quand vous lisez un fichier audio (.mp3, .flac, etc.), le stream vidéo doit quand même être valide.

Dans le panneau **Audio-Only Background** :
- Cliquez `Browse…` pour sélectionner une image (PNG/JPG)
- Sans image configurée : fond noir automatique

---

## Mode Raspberry Pi / Lightweight

Activez le **mode léger** via la case `Lightweight mode` dans Stream Settings.

### Différences activées

| Fonctionnalité | Mode normal | Mode léger |
|----------------|-------------|------------|
| Rendu vidéo mpv | `vo=gpu` + HW decode | `vo=x11`, pas de HW decode |
| FPS stream | 30 | 25 |
| Bitrate vidéo | 2500k | 1500k |
| Preset x264 | veryfast | ultrafast |
| Overhead CPU global | Standard | Réduit ~30-40% |

---

## Comportements automatiques

### Auto-avancement

Quand un média se termine naturellement, le suivant démarre automatiquement.
Si c'était le dernier, l'application revient à l'état IDLE.

### Gestion des erreurs de lecture

Si un fichier est illisible (corrompu, codec manquant) :
- Le fichier est marqué `● ERROR` en rouge
- L'application passe automatiquement au suivant
- Un message d'erreur apparaît dans la barre de statut et les logs

### Stream et changement de média

Si le stream est actif pendant un changement de média :
- Le stream s'arrête brièvement (~1-2 secondes)
- Redémarre automatiquement avec le nouveau média

> **Note V1 :** Cette brève coupure est une limitation connue. Elle sera résolue en V2.

### Fermeture de l'application

À la fermeture :
1. La lecture est arrêtée proprement
2. Le stream FFmpeg est terminé (SIGTERM → SIGKILL si nécessaire)
3. Les paramètres sont sauvegardés automatiquement

---

## Logs

Le panneau de logs en bas affiche :
- Les événements importants de l'application (bleu/blanc)
- Les avertissements (orange)
- Les erreurs (rouge)
- La sortie FFmpeg brute (gris)

Le fichier de log est écrit dans `logs/app.log` (rotation automatique, 5MB max).

Pour vider l'affichage : bouton `Clear` dans le header du panneau.

---

## Résolution de problèmes

### La preview vidéo est noire

1. Vérifiez que `libmpv2` est installé : `sudo apt install libmpv2`
2. Sur Wayland : lancez avec `QT_QPA_PLATFORM=xcb ./run.sh`
3. Sur RPi : activez le mode léger

### FFmpeg introuvable

```bash
sudo apt install ffmpeg
ffmpeg -version  # doit afficher la version
```

### "RTMP URL not configured"

Renseignez le champ **Server URL** dans Stream Settings avant de cliquer Start Stream.

### "Connection refused" dans les logs

- Vérifiez que le serveur RTMP est accessible : `ping <votre-serveur>`
- Vérifiez que la clé de stream est correcte
- Vérifiez les ports firewall (RTMP : 1935)

### L'application est lente sur RPi

1. Activez **Lightweight mode** dans Stream Settings
2. Lancez avec `./run.sh --rpi`
3. Désactivez la preview : `./run.sh --no-preview`

### Crash au démarrage

Consultez les logs dans `logs/app.log` pour le message d'erreur exact.
