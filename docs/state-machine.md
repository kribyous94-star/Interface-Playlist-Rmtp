# Machine à états — Référence complète

## PlaybackStateMachine

### Diagramme

```
                          ┌─────────────┐
                          │    IDLE     │◄──────────────────────────────┐
                          └──────┬──────┘                               │
                                 │ set_current_index()                  │
                                 │ play_or_pause()                      │
                                 ▼                                       │
                         ┌───────────────┐                              │
                    ┌────│   LOADING     │────┐                         │
                    │    └───────────────┘    │ error                   │
                    │ media_started()         ▼                         │
                    ▼                   ┌─────────┐                     │
              ┌──────────┐              │  ERROR  │──────────────────►  │
              │ PLAYING  │◄─ resume ─── └─────────┘   LOADING (next)    │
              └────┬─────┘                                               │
                   │                                                     │
       ┌───────────┼───────────┐                                         │
       │           │           │                                         │
       ▼           ▼           ▼                                         │
   ┌────────┐  ┌────────┐  ┌───────┐                                    │
   │ PAUSED │  │STOPPED │  │ ENDED │                                    │
   └──┬─────┘  └───┬────┘  └───┬───┘                                    │
      │ resume     │ (→IDLE)   │ has_next → LOADING                     │
      └────────────┴───────────┴────────────────────────────────────────┘
                              no_next → IDLE
```

### Tableau de transitions

| État courant | Transition autorisée vers | Déclencheur |
|---|---|---|
| IDLE | LOADING | Chargement d'un item |
| IDLE | STOPPED | Stop explicite (no-op mais permis) |
| LOADING | PLAYING | mpv émet `start-file` |
| LOADING | ERROR | mpv émet erreur |
| LOADING | STOPPED | Stop demandé pendant chargement |
| PLAYING | PAUSED | `pause()` appelé |
| PLAYING | STOPPED | `stop()` appelé |
| PLAYING | ENDED | mpv émet fin naturelle |
| PLAYING | ERROR | mpv émet erreur de lecture |
| PLAYING | LOADING | Skip / item suivant |
| PAUSED | PLAYING | `resume()` appelé |
| PAUSED | STOPPED | `stop()` appelé |
| PAUSED | LOADING | Skip pendant pause |
| STOPPED | IDLE | Transition de nettoyage |
| STOPPED | LOADING | Reprise après stop |
| ENDED | LOADING | Auto-advance si playlist non vide |
| ENDED | IDLE | Playlist épuisée |
| ERROR | LOADING | Auto-advance item suivant |
| ERROR | IDLE | Pas de suivant disponible |

### Transitions **interdites** (exemples)

| De | Vers | Raison |
|---|---|---|
| IDLE | PLAYING | Doit passer par LOADING |
| IDLE | PAUSED | Impossible de mettre en pause sans avoir chargé |
| PAUSED | ENDED | La fin naturelle ne peut arriver si en pause |
| ENDED | PLAYING | Doit recharger via LOADING |
| ERROR | PLAYING | Doit recharger |

---

## StreamStateMachine

### Diagramme

```
                    start_stream()
  ┌──────────────────────────────────────────────────┐
  │                                                  │
  ▼           ┌─────────────────────────────┐        │
DISCONNECTED ─┤─► CONNECTING ──► STREAMING ─┼──► STOPPING ──► DISCONNECTED
              │       │               │      │
              │       │ error         │ error│
              │       ▼               ▼      │
              └────── ERROR ───────────►─────┘
                        │
                        └──► DISCONNECTED (reset manuel)
```

### Tableau de transitions

| État courant | Transition autorisée vers | Déclencheur |
|---|---|---|
| DISCONNECTED | CONNECTING | `start_stream()` appelé |
| CONNECTING | STREAMING | FFmpeg connecté (frame= détecté en stderr) |
| CONNECTING | ERROR | FFmpeg exit ≠ 0 ou timeout |
| CONNECTING | DISCONNECTED | `stop_stream()` pendant connexion |
| STREAMING | STOPPING | `stop_stream()` appelé |
| STREAMING | ERROR | FFmpeg crash inattendu |
| STOPPING | DISCONNECTED | FFmpeg terminé proprement |
| STOPPING | ERROR | Kill timeout |
| ERROR | DISCONNECTED | Reset manuel (bouton stop ou restart) |
| ERROR | CONNECTING | Tentative de reconnexion |

---

## AppController — règles métier associées aux transitions

### Quand PlaybackState → ENDED

```
AppController._on_media_finished()
  → playlist.advance()
    → si has_next: set_current_index(next) → LOADING
    → sinon:       current_index = -1     → IDLE
```

### Quand PlaybackState → ERROR

```
AppController._on_media_error()
  → playlist.set_status(idx, ERROR)
  → error_message.emit("Media error: ...")
  → _advance_to_next(skip=True)
     → idem ENDED
```

### Quand StreamState → ERROR (depuis STREAMING)

```
StreamController._on_process_exit(code != 0)
  → stream_sm.transition(ERROR)
  → stream_error.emit(message)
  → AppController._on_stream_error()
     → error_message.emit("Stream error: ...")
     # Pas de redémarrage automatique en V1 — l'utilisateur clique Start Stream
```

### Quand l'item courant est supprimé de la playlist

```
AppController.remove_item(index)
  → playback.stop()
  → playlist.remove_item(index)
  → si playlist non vide:
       next_idx = min(index, len-1)
       playlist.set_current_index(next_idx)  → LOADING
    sinon:
       playback_sm.transition(IDLE)
       current_item_changed.emit(None)
```

### Quand `next_item()` est appelé pendant LOADING

```
AppController.next_item()
  → si LOADING: _auto_advance_pending = True ; return
  → (quand PLAYING sera atteint, l'AppController vérifiera _auto_advance_pending)
  # Note : dans la V1 courante, l'auto_advance_pending n'est pas encore
  # reconnecté dans _on_media_started — à implémenter si le cas se présente souvent
```

---

## Impacts UI par état

### PlaybackState → impact UI

| État | btn_play | btn_stop | seek_slider | status_bar | preview overlay |
|------|----------|----------|-------------|------------|-----------------|
| IDLE | `▶` | disabled | disabled | `● IDLE` | — |
| LOADING | `…` | disabled | disabled | `● LOADING` | nom du fichier |
| PLAYING | `⏸` | enabled | enabled | `▶ PLAYING` | nom du fichier |
| PAUSED | `▶` | enabled | enabled | `⏸ PAUSED` | nom du fichier |
| STOPPED | `▶` | disabled | disabled | `⏹ STOPPED` | — |
| ENDED | `▶` | disabled | disabled | `⏹ ENDED` | — |
| ERROR | `▶` | disabled | disabled | `✕ ERROR` | — |

### StreamState → impact UI

| État | btn_start | btn_stop | status_label | status_bar |
|------|-----------|----------|--------------|------------|
| DISCONNECTED | enabled | disabled | `● Offline` | `Stream: Offline` |
| CONNECTING | disabled | disabled | `● Connecting…` | `Stream: Connecting…` |
| STREAMING | disabled | enabled | `● Live fps bitrate` | `Stream: ● LIVE` |
| STOPPING | disabled | disabled | `● Stopping…` | `Stream: Stopping…` |
| ERROR | enabled | disabled | `● Error` | `Stream: ✕ ERROR` |
