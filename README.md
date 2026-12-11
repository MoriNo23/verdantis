<div align="center">
  <img src="assets/verdantis-banner-logo.png" alt="Verdantis — Wayland notification daemon" width="640" />
  <p><strong>Own the notifications. Keep the desktop yours.</strong></p>
  <p>
    <a href="https://github.com/MoriNo23/verdantis/actions/workflows/ci.yml"><img src="https://github.com/MoriNo23/verdantis/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <img src="https://img.shields.io/badge/version-0.19.0-blue" alt="version 0.19.0" />
    <img src="https://img.shields.io/badge/Python-3.13-blue" alt="Python 3.13" />
    <img src="https://img.shields.io/badge/GTK-4%20%2B%20GSK-orange" alt="GTK4 + GSK" />
    <img src="https://img.shields.io/badge/platform-Wayland%20%7C%20X11-lightgrey" alt="Wayland / X11" />
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license" /></a>
  </p>
</div>

# Verdantis

Desktop notification daemon for **Wayland (KDE Plasma 6)**. It owns
`org.freedesktop.Notifications` on the session bus and draws its own toasts
with GTK4 + GSK + gtk4-layer-shell — no cairo in the render pipeline, no Plasma
dependency. A replacement for mako/deadd. The stack is a queue, not a parade:
notifications show in arrival order and nothing covers anything.

> [!NOTE]
> Stable daily driver: KDE Plasma 6 on Wayland. Other `wlr-layer-shell`
> compositors (Sway, Hyprland) work too; GNOME/Mutter is not supported.
> Protocol contract: [freedesktop.org Notifications 1.2](https://specifications.freedesktop.org/notification-spec/1.2.0/).

- **Strict FIFO stack** — max 2 toasts on screen, a queue of up to 20
  behind; `urgency` changes duration and style, never position.
- **Crisp text on any machine** — antialiasing resolved by GSK, not inherited
  from fontconfig (subpixel AA tints text over translucent surfaces).
- **Dark vibrancy / physical depth** — gradient card, 1 px hairline, cascading
  shadow between the two stacked toasts, and action buttons that sink when
  pressed. Simulated with alpha + gradient (≥ 0.90): GSK does not expose a real
  backdrop blur on a layer-shell, so no pixel match with Notification Center is
  promised.
- **Own look** — emerald vector mark (notification frame, bell and circuit
  traces), an 80 px image slot on every toast, a time wipe, and hover pauses
  expiry. The app line takes its tint from the app icon.
- **History + replay** — every notification is archived to disk and can be
  re-shown with the real render through the CLI (`list` / `replay` /
  `clear`).
- **Honest freedesktop.org 1.2 contract** — only capabilities that actually
  work are announced.

```
                     360 px
┌───────────────────────────────────────────────┐
│ ╭─────╮  [16px]  Brave - Tab title            │
│ │ IMG │  Toast title                          │
│ │ 80px│  Sanitized body, wrapped…             │
│ ╰─────╯  [ Reply ]    [ Archive ]             │
└───────────────────────────────────────────────┘
   │          │
   │          └─ app line + title + body ("See more") + actions
   └─ left image: ALWAYS present (80 px); notification image →
      exact .desktop icon → initial-letter placeholder

Time wipe: a full-height tint whose front sweeps right to left — the part
already swept (the right side) stays tinted. While the pointer is over the
toast, expiry pauses (on leave it resumes with the remaining time). Any toast,
persistent or timed, has a 28 px dismiss rail with a circular button that
brightens on hover; its hit area is the whole rail, even if the pointer is not
over the button.
```

## Requirements

- **KDE Plasma 6 on Wayland** — the tested daily driver. Other compositors
  with wlr-layer-shell support (Sway, Hyprland) should work; GNOME/Mutter is
  not supported (no layer-shell protocol).
- GTK 4.18+ (tested on 4.18.6), `gtk4-layer-shell` 1.0.4+ (runtime and dev
  packages) and `python3-gi` from your distro — the venv uses the system
  GObject-introspection libraries.
- Python 3.13 with `venv` + pip, and a systemd user session.
- Debian/Ubuntu are the tested target (`install.sh` runs `apt`); on other
  distros, install the system packages above by hand.

## Install

```bash
./install.sh                                      # apt deps + .venv/
systemctl --user enable --now verdantis.service   # daemon as a user service
```

Only one process can own `org.freedesktop.Notifications`: stop any other
notification daemon (mako, deadd, …) so Verdantis can take the bus name.
Check the current owner with:

```bash
busctl --user list | grep Notifications
```

## Daemon (normal use)

Apps send notifications over DBus and Verdantis draws them:

```bash
systemctl --user status verdantis.service
busctl --user call org.freedesktop.Notifications \
  /org/freedesktop/Notifications org.freedesktop.Notifications GetServerInformation
# => ssss "Verdantis" "MoriNo23" "0.19.0" "1.2"
```

### Stack rules

- Max **2 toasts on screen**; the rest wait in line.
- The line is **FIFO by arrival**: no type (low/normal/critical) wins a slot
  or skips ahead — `urgency` only changes duration and style, never position.
- A **critical** notification (`urgency=2`) never expires on its own: only the
  user closes it. It carries a soft red (`#ef9a9a`) left rail. A compact badge
  below the stack reports how many notifications are still waiting.
- The line is **capped at 20**: in a flood the oldest entries are dropped,
  the newest always get in.
- **A toast is not created until there is a visual slot**: waiting entries
  are data — no window, no timer.
- The slot frees when a toast **expires** or the user **closes** it; the
  first in line enters at that moment.
- An incoming toast **never covers** an existing one: its first frame
  already sits in its slot (below the one above, with the 12 px gap).
- Text is rasterized by GSK: crisp on any machine, without inheriting fontconfig
  subpixel rendering.

## History & replay (CLI)

Every notification (except `transient` ones) is archived to
`$XDG_DATA_HOME/verdantis/history.jsonl` — capped at 1000 records — with a
copy of the image bytes — including `image-data` with no file path (browser
favicons live in `/tmp` and die with the session). That history is what replay
reproduces **in production**:

```bash
.venv/bin/python src/verdantis.py list --last 20        # table: id, date, app, summary
.venv/bin/python src/verdantis.py replay --last 5       # re-shows them, one by one
.venv/bin/python src/verdantis.py replay --id 42        # one specific record
.venv/bin/python src/verdantis.py replay --app brave    # filter by app (substring)
.venv/bin/python src/verdantis.py replay --last 10 --duration 3000   # override duration (ms)
.venv/bin/python src/verdantis.py clear --yes           # wipe history + icons (irreversible)
```

| Flag | Default | Description |
|---|---|---|
| `--last N` | `20` for `list`, `5` for `replay` | How many records, in arrival order (oldest first); `0` = no limit |
| `--app X` | | Case-insensitive substring filter on the app name |
| `--id N` | | The **most recent** record with that id (ids repeat: every daemon restart resets the counter); wins over `--last` |
| `--duration MS` | the archived value | Overrides duration (handy for persistent toasts, which carry `0`) |
| `--yes` | | Mandatory confirmation for `clear` |

Replay **does not go through the bus**: it uses the daemon's render (Wayland
layer-shell, or the X11 fallback with `--force-fallback`), it does not
re-archive, dedup does not filter it, and it works even when the daemon is
not the owner of `org.freedesktop.Notifications`. Since there is no sender,
a click opens the archived URL with `xdg-open` and does not emit
`ActionInvoked`; with no archived URL a click does nothing (default cursor,
nothing promised). Reproduced buttons do not fire: without a sender there is
no action to run.

## Tray icon & notification center

The daemon exports its own `org.kde.StatusNotifierItem`, so it sits in the KDE
systray next to the others. Left click opens the notification center: queued
notifications move to "Unread" and the toast pump pauses (visible toasts close
and stay in history). The window has "Unread"/"All" filters, three densities
(Compact / Comfortable / Detailed), app avatars, and per-item Open / Copy /
Dismiss actions; the header can mark everything read or clear history. The
tray title and menu show the unread count. Right click still lists "Abrir
historial" and "Limpiar historial".

Selecting a row never replays the toast: replay stays in the CLI (`verdantis
replay`). Per-item "Open" emits `ActionInvoked` (or opens the archived URL when
there is no sender).

No Qt and no Plasma applet reuse: the Plasma notification applet only reads the
model of *its* daemon — invalid while Verdantis owns
`org.freedesktop.Notifications` — and is GPL, while this repo is MIT. The systray
item is plain D-Bus on the same `Gio` connection, and the center is a GTK4
window built from `history_store` plus the live unread queue. Without a
StatusNotifierWatcher the item is still exported and the daemon works as before.

## One-shot (no daemon)

```bash
.venv/bin/python src/verdantis.py --title "Hello" --body "World" --icon icon.png --image photo.jpg --corner top-right
```

| Flag | Default | Description |
|---|---|---|
| `--title` | `Notificación` | Title |
| `--body` | `""` | Body |
| `--icon` | `None` | Left image (80 px slot) |
| `--app-icon` | `None` | 16 px app logo in the app line |
| `--app-name` | `""` | App line (Brave, Telegram…) |
| `--image` | `None` | Big image (banner) |
| `--duration` | `6000` | Duration, ms (mirrors the daemon default) |
| `--margin` | `16` | Screen edge margin, px |
| `--corner` | `top-right` | `top-right`, `top-left`, `bottom-right`, `bottom-left` |
| `--accent` | `#80cbc4` | Accent color, hex (identity default, `app_info.DEFAULT_ACCENT`) |
| `--force-wayland` | | Force the GTK4 + gtk4-layer-shell backend |
| `--force-fallback` | | Force the X11 fallback branch |
| `--daemon` | | Start as the DBus daemon |

## Backends

- **Wayland**: GTK4 + GSK + gtk4-layer-shell (precise corner anchoring).
- **X11/fallback**: GTK4 (`Gtk.Window` positioned via `move()`, no layer-shell);
  on Wayland without layer-shell the one-shot fails cleanly (stderr + non-zero
  exit), no fallback.

## Project structure

```text
src/
  verdantis.py            entry point: --daemon, CLI (list/replay/clear), one-shot
  daemon.py               DBus name owner: Notify/CloseNotification/signals, queue
  toast_helpers.py        app icons, URLs, verification codes, clipboard
  toast_core.py           layout metrics + GSK primitives (surface > card for shadow)
  toast_window.py         toast card + layer-shell surface (re-exports the above)
  x11_window.py           X11 fallback (positionable window), reuses the card
  replay.py               history CLI + the shared render branch
  systray.py              StatusNotifierItem + DBusMenu (KDE systray)
  notification_center.py  notification center (unread + history, densities, actions)
  history_store.py        JSONL store + image byte copies (best-effort)
  app_info.py             single source of identity (name, id, vendor, accent)
assets/                vector-born PNG brand: 16–512 px icon, squircle app icon, 1600x520 wordmark
tests/                 D-Bus contract, audit, history/replay + sensitivity metatests
mockups/               Next.js visual docs of the toast (may diverge)
```

## Brand assets

The identity is drawn from mathematical Bézier curves (notification frame,
bell, D-Bus queue pills, circuit traces and the octopus silhouette), exported
to transparent PNG at several sizes:

| Asset | Use |
|---|---|
| `assets/verdantis-icon.png` | 512 px mark — README, systray source, hicolor installs |
| `assets/verdantis-icon-squircle.png` | 512 px mark with GNOME-style squircle container |
| `assets/verdantis-icon-{16,32,64,128}.png` | system tray / panel / dock / app grid scales |
| `assets/verdantis-banner-logo.png` | 1600×520 wordmark used in the header above |

The systray `StatusNotifierItem` ships the real mark as its `IconPixmap`
(`systray._pixmap_verdantis`), so it no longer draws a placeholder letter.
On install, the icon is also copied to `hicolor/*/apps/verdantis.png` so themed
icon lookups can resolve `verdantis` by name.

## Mockups

`mockups/` is a Next.js app that documents the toast visually: variants,
geometry and tokens. It is documentation and **may diverge** — the source of
truth for behavior is `openspec/specs/` plus the code.

```bash
cd mockups
pnpm i
pnpm dev      # http://localhost:3000
```

Pages: `/` (variants), `/anatomia` (px dimensions), `/tokens` (palette and
metrics).

## Development

```bash
.venv/bin/python -m pytest tests/ -q     # D-Bus contract, audit, replay (+ metatests)
.venv/bin/python scripts/dbus_check.py   # end-to-end Notify -> CloseNotification
bash scripts/visual_check.sh             # deterministic offscreen toast reftest
bash scripts/visual_check.sh --live      # optional on-screen smoke (needs a live session)
```

The visual reftest renders the real widget through GSK to PNG, so it does not
depend on KWin granting screenshots. CI (`.github/workflows/ci.yml`) runs the
suite plus `pip-audit` and `pip check`.

- Product map: `PRD.md`.
- Formal behavior truth: `openspec/specs/`.
- Dev conventions: `AGENTS.md`.

## Contributing

Issues are welcome. For bug reports please include your distro/compositor,
the server version (`busctl --user call ... GetServerInformation`) and the
steps to reproduce.

Pull requests: open an issue first — this is a single-author project and
review may take a while. Keep the test suite green and follow the
conventions in `AGENTS.md` (code, comments and commits are in Spanish).

## License

[MIT](LICENSE)
