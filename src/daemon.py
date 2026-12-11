"""Dueño de `org.freedesktop.Notifications`: cola FIFO, señales, bandeja y centro."""

import ctypes
import ipaddress
import json
import os
import socket
import sys
import time
os.environ.setdefault('GDK_BACKEND', 'wayland')

# libgtk4-layer-shell ANTES de gi: sin RTLD_GLOBAL, is_supported() da False
# por el orden de linking con libwayland. Verificado en este equipo.
ctypes.CDLL('libgtk4-layer-shell.so.0', mode=ctypes.RTLD_GLOBAL)

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Gtk4LayerShell', '1.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, Gtk4LayerShell, GLib, Gio

from app_info import APP_ID, APP_NAME, DEFAULT_ACCENT, VENDOR, accent_for
from toast_window import (
    ToastWindow,
    _extract_markup_url,
)
# Después de toast_window: ese import carga layer-shell con RTLD_GLOBAL antes
# de gi (ver pitfall en AGENTS.md).
from toast_helpers import _open_url
import history_store

VERSION = "0.20.2"
_NOMBRE_BUS = "org.freedesktop.Notifications"
# Cada cuánto se reintenta reclamar el bus si otro daemon (plasmashell) lo tomó.
REINTENTO_BUS_S = 30
# Versión del spec freedesktop que el daemon realmente sirve (posición 4 de
# GetServerInformation). 1.2 es lo que declaran dunst/mako/Plasma 6.3.6: no
# hay features de 1.3 implementadas, no se anuncia.
SPEC_VERSION = "1.2"

# Fuente simbólica del cierre → razón NotificationClosed del spec 1.2
# (1=expiró, 2=usuario, 3=CloseNotification). Único mapeo del contrato:
# la UI comunica la fuente ("timeout"/"user"/"action"/"dbus-close"), nunca
# el número. None como fuente = cierre silencioso (replaces/dedup).
_RAZONES = {"timeout": 1, "user": 2, "action": 2, "dbus-close": 3}


def _reason_for(source):
    """Fuente simbólica → razón del spec; None = no emitir señal."""
    return _RAZONES.get(source)


def _debe_archivar(hints):
    """¿La notificación va al historial del replay? Las `transient` no: la app
    las trata como efímeras (nada que volver a ver)."""
    return not hints.get("transient", False)


def _local_path(p):
    """Convierte file:///ruta → /ruta (Brave/Chrome mandan el icono del tab como
    file:// URI; os.path.exists falla con el prefijo)."""
    if p and p.startswith("file://"):
        return p[len("file://"):]
    return p


def _dedup_key(app_name, summary, body, sender=""):
    """Clave de duplicado para una notificación, normalizada.

    El problema real que resuelve la dedup: varias apps (pestañas web,
    PWAs, scripts que spamean) NO usan replaces_id y emiten la MISMA
    notificación N veces seguidas -> N toasts idénticos encimados.

    La clave se basa en lo que el usuario percibe como "el mismo evento":
    app + contenido (summary+body). Se normaliza a minúsculas y se colapsan
    espacios/tabs para que variaciones triviales (mayúsculas, dobles saltos)
    no rompan la igualdad; la app_name se normaliza igual (vars "WhatsApp Web"
    vs "whatsapp web").

    sender (el D-Bus unique name) NO forma parte de la clave: dos emisores
    distintos con el mismo contenido son, casi siempre, la misma pestaña
    compartiendo el bus. Sobresele nosotros discriminarlo; el dedup es sobre
    lo que el usuario ve.
    """
    def norm(s):
        return " ".join((s or "").lower().split())

    return "{}|{}|{}".format(norm(app_name), norm(summary), norm(body))


def _pick_action_key(actions):
    """Devuelve la action key que el sender registró para el click del cuerpo
    (spec 1.2): "default" si el sender la proveyó; None si no — jamás la
    primera key real por defecto (un click casual del cuerpo no puede
    disparar un "delete" invisible).
    """
    if not actions or len(actions) < 2:
        return None
    for i in range(0, len(actions) - 1, 2):
        if actions[i] == "default":
            return "default"
    return None


def _image_data_to_png(image_data):
    """Tupla/GVariant de `image-data` → bytes PNG para el historial."""
    try:
        w, h, rowstride, has_alpha, bps, n_channels, data = image_data
        if isinstance(data, GLib.Variant):
            data = bytes(data.unpack())
        else:
            data = bytes(data)
        pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB,
            bool(has_alpha), int(bps), int(w), int(h), int(rowstride))
        ok, buf = pixbuf.save_to_bufferv("png", [], [])
        return bytes(buf) if ok else None
    except Exception:
        return None


def _badge_text(n):
    """Texto del badge de pendientes; vacío si no hay cola."""
    if n <= 0:
        return ""
    return ("+%d notificación en espera" % n if n == 1
            else "+%d notificaciones en espera" % n)


class _PendingBadge:
    """Franja compacta debajo de la pila con el número de notis en espera.

    Layer-shell TOP, sin teclado (no le roba el foco a la app activa). Se crea
    bajo demanda: el daemon vive sin ventanas mientras no hay notificaciones.
    """

    def __init__(self, corner, margin=16):
        self._corner = corner
        self._margin = margin
        css = Gtk.CssProvider()
        css.load_from_string(
            ".verdantis-badge { background: rgba(30,30,44,0.94);"
            " color: %s; font-weight: 600; font-size: 12px;"
            " border-radius: 8px; padding: 5px 10px; margin: 0 16px; }"
            % DEFAULT_ACCENT)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.window = Gtk.Window()
        self.window.set_decorated(False)
        self.window.set_focusable(False)
        self.window.add_css_class("verdantis-badge-window")
        try:
            from toast_window import _add_window_css
            _add_window_css()
        except Exception:
            pass
        Gtk4LayerShell.init_for_window(self.window)
        Gtk4LayerShell.set_layer(self.window, Gtk4LayerShell.Layer.TOP)
        Gtk4LayerShell.set_namespace(self.window, APP_ID)
        Gtk4LayerShell.set_keyboard_mode(
            self.window, Gtk4LayerShell.KeyboardMode.NONE)
        for edge in corner.split("-"):
            Gtk4LayerShell.set_anchor(
                self.window, getattr(Gtk4LayerShell.Edge, edge.upper()), True)
        self.label = Gtk.Label()
        self.label.add_css_class("verdantis-badge")
        self.window.set_child(self.label)

    def update(self, count, offset):
        if count <= 0:
            self.window.set_visible(False)
            return
        self.label.set_label(_badge_text(count))
        if "top" in self._corner:
            Gtk4LayerShell.set_margin(
                self.window, Gtk4LayerShell.Edge.TOP, self._margin + offset)
        else:
            Gtk4LayerShell.set_margin(
                self.window, Gtk4LayerShell.Edge.BOTTOM, self._margin + offset)
        self.window.present()


def _duration_for(expire_timeout, is_resident, urgency):
    """Duración efectiva en ms. Critical nunca expira (spec 1.2, elección
    de producto: una alerta crítica no desaparece mientras no se la cierre)."""
    if urgency == 2 or expire_timeout == 0 or is_resident:
        return 0
    return expire_timeout if expire_timeout > 0 else 6000


def _is_pwa(desktop_entry):
    """¿La notificación viene de una PWA instalada (webapp del navegador)?

    Chromium/Brave crean un .desktop propio al instalar la webapp, con
    `Exec=.../brave --app-id=<id>` y `StartupWMClass=crx_<id>`. El navegador
    manda ese .desktop en el hint `desktop-entry`. Distinguirlo del navegador
    genérico (brave-browser.desktop / firefox.desktop) permite no disparar
    xdg-open (que abriría una ventana-PWA duplicada): la PWA ya re-enfoca su
    propia ventana al recibir ActionInvoked.
    """
    if not desktop_entry:
        return False
    name = desktop_entry
    if not name.endswith(".desktop"):
        name = name + ".desktop"
    candidates = [
        os.path.expanduser(os.path.join("~/.local/share/applications", name)),
        os.path.join("/usr/share/applications", name),
        os.path.expanduser(os.path.join("~/.local/share/applications", desktop_entry)),
    ]
    path = next((c for c in candidates if os.path.exists(c)), None)
    if not path:
        base = desktop_entry.lower()
        if ("brave-" in base or "chrome-" in base) and "browser" not in base:
            return True
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read()
    except Exception:
        return False
    return ("--app-id=" in content) or ("crx_" in content)


NOTIFICATIONS_XML = '''
<node>
  <interface name="org.freedesktop.Notifications">
    <method name="Notify">
      <arg type="s" name="app_name" direction="in"/>
      <arg type="u" name="replaces_id" direction="in"/>
      <arg type="s" name="app_icon" direction="in"/>
      <arg type="s" name="summary" direction="in"/>
      <arg type="s" name="body" direction="in"/>
      <arg type="as" name="actions" direction="in"/>
      <arg type="a{sv}" name="hints" direction="in"/>
      <arg type="i" name="expire_timeout" direction="in"/>
      <arg type="u" name="id" direction="out"/>
    </method>
    <method name="CloseNotification">
      <arg type="u" name="id" direction="in"/>
    </method>
    <method name="GetCapabilities">
      <arg type="as" name="caps" direction="out"/>
    </method>
    <method name="GetServerInformation">
      <arg type="s" name="name" direction="out"/>
      <arg type="s" name="vendor" direction="out"/>
      <arg type="s" name="version" direction="out"/>
      <arg type="s" name="spec_version" direction="out"/>
    </method>
    <signal name="NotificationClosed">
      <arg type="u" name="id"/>
      <arg type="u" name="reason"/>
    </signal>
    <signal name="ActionInvoked">
      <arg type="u" name="id"/>
      <arg type="s" name="action_key"/>
    </signal>
  </interface>
</node>
'''


def _ip_local(host):
    """Detecta loopback/privada aunque venga en decimal, hex o IPv6 mapeada."""
    h = host.lower().split("%", 1)[0]
    if h in ("localhost", "") or h.endswith(".localhost"):
        return True
    candidatos = [h]
    try:
        candidatos.append(str(ipaddress.IPv4Address(int(h, 16)))) if h.startswith("0x") else None
        if h.isdigit():
            candidatos.append(str(ipaddress.IPv4Address(int(h))))
    except (ValueError, OverflowError):
        pass
    for c in list(candidatos):
        try:
            candidatos.append(str(ipaddress.ip_address(c)))
        except ValueError:
            pass
    # inet_aton acepta formas cortas (127.1) y octales (0177.0.0.1).
    try:
        candidatos.append(str(ipaddress.IPv4Address(socket.inet_aton(h))))
    except (OSError, ValueError):
        pass
    for c in candidatos:
        try:
            ip = ipaddress.ip_address(c)
        except ValueError:
            continue
        mapped = getattr(ip, "ipv4_mapped", None)
        if (ip.is_loopback or ip.is_private or ip.is_link_local
                or ip.is_unspecified
                or (mapped and (mapped.is_loopback or mapped.is_private))):
            return True
    return False


def _hint_para_historial(valor):
    """Solo escalares: un GLib.Variant binario no se guarda como texto."""
    if isinstance(valor, (str, int, float, bool)):
        return valor
    if isinstance(valor, GLib.Variant):
        try:
            plano = valor.unpack()
            if isinstance(plano, (str, int, float, bool)):
                return plano
        except Exception:
            pass
    return None


def _is_local_url(url):
    """True si la URL apunta a la maquina local o red privada (RFC1918).

    localhost / 127.0.0.0/8 / ::1 / 0.0.0.0 / 192.168.x / 10.x / 172.16-31.x.
    Jamas es un destino legitimo de una notificacion: abrirlo con xdg-open
    suele ser un bug o una url inyectada (p.ej. el propio servidor del tester).
    """
    if not url:
        return True
    hostport = url.split("://", 1)[-1].split("/", 1)[0]
    # IPv6 entre corchetes: [::1] o [::1]:puerto -> host = ::1
    if hostport.startswith("["):
        host = hostport.split("]", 1)[0].strip("[]")
    else:
        host = hostport.split(":", 1)[0]
    host = host.lower()
    if _ip_local(host):
        return True
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    if host.startswith("127."):
        return True
    parts = host.split(".")
    if len(parts) == 4:
        try:
            a, b, c, _ = (int(p) for p in parts)
            return (a == 10
                    or (a == 192 and b == 168)
                    or (a == 172 and 16 <= b <= 31))
        except ValueError:
            return False
    return False


class NotificationManager:
    # Cuántos toasts conviven en pantalla. El resto ESPERA en la cola FIFO hasta
    # que se libere un hueco (spec `toast-stack`, "La pila muestra dos toasts a
    # la vez"): la capacidad es la misma para cualquier `urgency`.
    MAX_VISIBLE = 2
    # Gap entre cards de la pila, en px. Autoridad única: lo suman `_stack_offsets`
    # al calcular el offset de cada card (spec `toast-stack`, "El reflow es
    # estable": el de abajo arranca a `alto_de_arriba + 12`). Antes este valor
    # estaba hardcodeado en `ToastWindow._apply_margins` (12) y la constante de
    # acá (8) no la usaba nadie: dos fuentes de verdad, la equivocada muerta.
    STACK_GAP = 12
    # Delay entre notificaciones de un mismo burst: evita que lleguen todas a la
    # vez cuando el sender dispara un flood (ej: 10 notis en <100ms). La cola se
    # drena una por vez, cada STAGGER_MS, en orden de LLEGADA (spec
    # `toast-orden-llegada`).
    STAGGER_MS = 400
    # Holdback del auto-close por posición en el stack: evita que un burst de
    # notificaciones (misma urgencia, llegadas juntas) venza TODAS a la vez.
    # Cada popup suma idx * CLOSE_STAGGER_MS a su duration, donde idx es su
    # posición en el stack al momento de mostrarse (ver _show_popup). Así
    # desaparecen escalonadas en vez de colapsar en una ventana de ~1.2s.
    CLOSE_STAGGER_MS = 800
    # Tope de la cola pendiente (spec toast-orden-llegada, escenario flood):
    # un burst deja de ser minutos de toasts stale y RAM fija. Se dropea la
    # MÁS VIEJA (estilo dunst); la recién llegada siempre entra.
    MAX_PENDING = 20
    # Todo contenido idéntico emitido dentro de esta ventana (seg) se considera
    # el MISMO evento y se reemplaza en vez de apilar un duplicado. Pasada la
    # ventana, dos notificaciones iguales vuelven a ser eventos legitimos
    # (p.ej. dos avisos separados con el mismo texto 30s después).
    DEDUP_WINDOW = 10.0

    def __init__(self, corner="top-right", scheduler=None):
        self._active = []
        # Cola de entrada pendiente de mostrar: lista de (nid, kwargs, urgency).
        self._pending = []
        # Notificaciones que esperaban toast y el usuario abrió el centro:
        # se manejan ahí (sin desfilar) hasta que las lea o descarte.
        self._unread = {}
        # Con el centro abierto no se muestran toasts nuevos: el pump queda
        # pausado y lo que llegue espera en `_pending` (badge visible).
        self._paused = False
        # Badge de pendientes: se crea bajo demanda (nunca en headless tests).
        self._badge = None
        # Callback al centro (lo inyecta NotificationDaemon). Necesario para el
        # atajo "N no leídas" del toast.
        self._open_center = None
        # scheduler inyectable (tests sin GLib): callable(ms, cb) -> id.
        # None => GLib.timeout_add sobre el MainLoop del daemon.
        self._scheduler = scheduler
        self._pump_scheduled = False
        self._next_id = 1
        self._corner = corner
        self._dbus_bus = None
        self._notifications = {}
        # dedup key -> (nid, timestamp): rastrea la última emisión de cada
        # contenido para detectar duplicados dentro de DEDUP_WINDOW.
        self._dedup = {}

    def set_dbus(self, bus):
        self._dbus_bus = bus

    def set_open_center(self, cb):
        """Inyecta el callback al centro (atajo 'N no leídas' del toast)."""
        self._open_center = cb

    def _schedule(self, ms, cb):
        if self._scheduler is not None:
            return self._scheduler(ms, cb)
        return GLib.timeout_add(ms, cb)

    def _ensure_pump(self):
        """Agenda (una sola vez) el drenado de la cola con el stagger fijo."""
        if self._pump_scheduled or not self._pending:
            return
        self._pump_scheduled = True
        self._schedule(self.STAGGER_MS, self._pump)

    def _pump(self):
        """Muestra a lo sumo UNA notificación pendiente por tick, respetando
        MAX_VISIBLE y el orden de llegada (FIFO, sin reordenar por `urgency`).
        Re-agenda si queda pendiente y hay hueco. Un-shot: retorna False para que
        GLib no lo repita."""
        self._pump_scheduled = False
        if self._paused:
            return False
        if self._pending and len(self._active) < self.MAX_VISIBLE:
            nid, kwargs, _urg = self._pending.pop(0)
            self._show_popup(nid, kwargs)
        if self._pending and len(self._active) < self.MAX_VISIBLE:
            self._pump_scheduled = True
            self._schedule(self.STAGGER_MS, self._pump)
        self._sync_badge()
        return False

    # ── cola ↔ centro de no leídas ───────────────────────────────────────

    def pause_pump(self):
        """Con el centro abierto no se muestran toasts nuevos."""
        self._paused = True

    def resume_pump(self):
        self._paused = False
        self._ensure_pump()

    def take_unread(self):
        """Traspasa la cola pendiente a "sin leer" y pausa el pump.

        Lo que esperaba turno deja de desfilar como toast: se maneja en el
        centro (abrir/descartar). Devuelve las entradas visibles para la vista.
        """
        self._paused = True
        # El centro es la superficie de ahora: las cards visibles se cierran
        # para no quedar flotando encima de la ventana normal (layer-shell TOP)
        # y porque su cola ya se maneja en el panel. Quedan en el historial.
        for _nid, popup in list(self._active):
            try:
                popup._close("user")
            except Exception:
                pass
        self._active = []
        for nid, kwargs, _urg in self._pending:
            info = self._notifications.get(nid, {})
            self._unread[nid] = {
                "id": nid,
                "timestamp": info.get("ts", time.time()),
                "app_name": kwargs.get("app_name", ""),
                "desktop_entry": kwargs.get("desktop_entry", ""),
                "summary": kwargs.get("titulo", ""),
                "body": kwargs.get("cuerpo", ""),
                "url": info.get("url", ""),
                "actions": list(info.get("actions", [])),
                "app_icon": kwargs.get("app_icon", ""),
                "icon_path": kwargs.get("icon_path"),
                "unread": True,
            }
        self._pending = []
        self._sync_badge()
        return self.unread_items()

    def unread_items(self):
        return list(self._unread.values())

    def unread_count(self):
        return len(self._unread)

    def resolve_unread(self, nid, source="user", activate=False):
        """Saca una no leída del centro y emite el cierre que la app espera.

        `activate=True` es "Abrir": dispara ActionInvoked/xdg-open (mismo
        camino que el click del toast) y después cierra con razón 2. Descartar
        solo cierra. Best-effort: nunca rompe la UI por un id que ya no está.
        """
        if nid not in self._unread:
            return False
        if activate:
            self._on_action_invoked(nid, None)
        self._unread.pop(nid, None)
        self._notifications.pop(nid, None)
        self._dedup = {k: v for k, v in self._dedup.items() if v[0] != nid}
        self._emit_closed(nid, source)
        self._drenar_cola()
        return True

    def _extract_url(self, hints):
        url = None
        try:
            kde_urls = hints.get("x-kde-urls")
            if kde_urls and len(kde_urls) > 0:
                url = kde_urls[0]
        except Exception:
            pass
        if not url:
            try:
                url = hints.get("url", "")
            except Exception:
                pass
        if not url:
            try:
                data = hints.get("data")
                if data:
                    if isinstance(data, bytes):
                        data = json.loads(data.decode("utf-8", errors="replace"))
                    if isinstance(data, dict):
                        url = data.get("url", "")
                    elif isinstance(data, str):
                        try:
                            url = json.loads(data).get("url", "")
                        except Exception:
                            url = data
            except Exception:
                pass
        if url and not url.startswith(("http://", "https://", "mailto:", "tel:")):
            url = ""
        # Jamas abrir urls apuntando a la maquina local/red privada: no es un
        # destino legitimo de notificacion y suele ser una url inyectada (p.ej.
        # el propio server del tester). Ver _is_local_url.
        if url and _is_local_url(url):
            url = ""
        return url

    def notify(self, app_name="", app_icon="", summary="", body="",
               actions=None, hints=None, expire_timeout=-1, replaces_id=0,
               sender=""):
        if hints is None:
            hints = {}
        if actions is None:
            actions = []

        if replaces_id > 0:
            # Reemplazo in-place: el card sigue vivo, NO es un cierre (spec
            # `contrato-dbus`) — fuente None = sin emisión.
            self._close_id(replaces_id, source=None)

        nid = self._next_id
        self._next_id += 1

        # Dedup por contenido: si la MISMA notificación (app + summary + body)
        # ya fue emitida en la ventana de DEDUP_WINDOW, reemplazamos la anterior
        # en vez de apilar un duplicado. Sirve para apps que spamean contenido
        # idéntico sin usar replaces_id (pestañas web, PWAs, scripts).
        now = time.time()
        key = _dedup_key(app_name, summary, body, sender)
        if key in self._dedup:
            old_id, old_ts = self._dedup[key]
            if now - old_ts <= self.DEDUP_WINDOW and old_id not in self._notifications:
                # La entrada quedó huérfana (p.ej. cerraron el popup) -> limpiar
                self._dedup.pop(key, None)
            elif now - old_ts <= self.DEDUP_WINDOW:
                # Duplicado real dentro de la ventana: cerrar el anterior para
                # que el nuevo lo reemplace sin dejar dos toasts iguales. No es
                # un cierre del contrato (spec `contrato-dbus`): fuente None.
                self._close_id(old_id, source=None)
                self._dedup.pop(key, None)
        self._dedup[key] = (nid, now)

        url = self._extract_url(hints)
        # URL de hyperlink en el body (body-hyperlinks): <a href="...">
        markup_url = _extract_markup_url(body)
        if not url and markup_url:
            url = markup_url
        desktop_entry = hints.get("desktop-entry", "") or app_name
        # Urgency: BYTE 0=low, 1=normal, 2=critical (spec freedesktop 1.2)
        urgency = hints.get("urgency", 1)
        try:
            urgency = int(urgency)
        except (TypeError, ValueError):
            urgency = 1
        if urgency not in (0, 1, 2):
            urgency = 1
        # Hints del spec freedesktop 1.2 que el daemon consume:
        #   resident      : bool — la app cierra la noti; el daemon NO la
        #                  auto-expira (forza duration=0). Confirmado en
        #                  KDE (notification.cpp:423) y mako.
        # transient no se archiva en el historial del replay (`_debe_archivar`).
        # category / sound-name / suppress-sound no se parsean: nada los consume
        # (ver el change eliminar-dashboard).
        is_resident = bool(hints.get("resident", False))
        self._notifications[nid] = {
            "actions": actions,
            "hints": hints,
            "url": url,
            "app_name": app_name,
            "desktop_entry": desktop_entry,
            "urgency": urgency,
            "sender": sender,
            "is_resident": is_resident,
            "ts": now,
        }

        image_left_path = _local_path(hints.get("image-path", ""))
        if not image_left_path or not os.path.exists(image_left_path):
            image_left_path = _local_path(app_icon) if app_icon and os.path.exists(_local_path(app_icon)) else ""

        app_icon_file = _local_path(app_icon) if app_icon and os.path.exists(_local_path(app_icon)) else ""

        image_data = hints.get("image-data", None)
        image_path = _local_path(hints.get("image-path", ""))
        banner_path = ""
        if image_path and os.path.exists(image_path) and image_path != image_left_path:
            banner_path = image_path

        kwargs = {
            "titulo": summary,
            "cuerpo": body,
            "icon_path": image_left_path if image_left_path else None,
            "image_path": banner_path if banner_path else None,
            "image_data_raw": image_data,
            # expire_timeout (spec freedesktop 1.2):
            #   == 0 -> persistente (requireInteraction del navegador: nunca expirar)
            #    > 0 -> ese valor en ms
            #    < 0 -> default del server (6000ms, ej -1 = "server default")
            # Confirmado en mako/dunst/KDE: 0 = sticky, -1 = default.
            # resident (hint): la app gestiona el cierre; el daemon NO auto-expira.
            # Igual que expire_timeout=0 (KDE notification.cpp:423).
            "duration": _duration_for(expire_timeout, is_resident, urgency),
            "corner": self._corner,
            "accent": accent_for(urgency, hints.get("accent")),
            "urgency": urgency,
            "app_name": app_name,
            # Path normalizado si el icono es un archivo existente; si no, el
            # string CRUDO del sender. Sin este "or app_icon" el 43.5% de las
            # notificaciones reales que mandan un nombre de tema pelado
            # ("network-wireless-disconnected", "dialog-warning", ...) llegaba
            # como "" y el popup no podía resolver el logo por tema.
            "app_icon": app_icon_file or app_icon,
            "desktop_entry": desktop_entry,
            # Fuente simbólica de cierre ("timeout"/"user"/"action"): la razón
            # del spec la resuelve el daemon (único mapeo, ver _RAZONES). El
            # popup llama cb(source) con UN solo argumento posicional.
            "on_close": lambda source="timeout", nid=nid: self._on_closed(nid, source),
            # La key viaja como PRIMER posicional (el widget llama
            # `on_click(key)`): si el lambda la declarara después de nid, se
            # la comería como nid (bug del live: el toast no se cerraba y
            # notify-send nunca recibía la action). nid queda por closure.
            "on_click": lambda action_key=None, nid=nid: self._on_action_invoked(nid, action_key),
            # Botones de acción (spec toast-acciones): la lista plana cruda
            # la parsea el widget (default fuera, dedup, cap 3). El hint
            # action-icons pide interpretar cada key como icono del tema.
            "actions": actions,
            "action_icons": bool(hints.get("action-icons", False)),
        }

        # Batching: toda notificación entra a la cola pendiente y se muestra
        # una por vez cada STAGGER_MS (ver _pump). Así un burst no aparece
        # todo de golpe: se van espaciando con delay controlado.
        #
        # La cola es FIFO POR LLEGADA y nada la reordena (spec
        # `toast-orden-llegada`): antes `_sort_pending` la ordenaba por
        # `urgency`, y la pila terminaba apilándose por tipo — un critical
        # tardío adelantaba a los que ya esperaban y un low se iba al fondo.
        # La `urgency` sigue viva donde sirve: duración y opacidad del card
        # (ToastWindow.__init__), nunca la posición.
        self._pending.append((nid, kwargs, urgency))
        # Tope de la cola: si ya está llena, la MÁS VIEJA sale (con su estado
        # limpio) para que la recién llamada entre siempre.
        while len(self._pending) > self.MAX_PENDING:
            old_nid, _, _ = self._pending.pop(0)
            self._notifications.pop(old_nid, None)
            self._dedup = {k: v for k, v in self._dedup.items()
                           if v[0] != old_nid}
        self._ensure_pump()
        self._sync_badge()

        # Historial en disco para `verdantis replay` (best-effort: nunca puede
        # tumbar una notificación; transient no se archiva).
        if _debe_archivar(hints):
            self._persist_to_disk(nid, app_name, app_icon, summary, body,
                                  actions, hints, expire_timeout, sender, url,
                                  image_left_path, app_icon_file, banner_path,
                                  kwargs["duration"], image_data=image_data)

        return nid

    def _persist_to_disk(self, nid, app_name, app_icon, summary, body, actions,
                         hints, expire_timeout, sender, url, image_left_path,
                         app_icon_file, banner_path, duration, image_data=None):
        """Archiva la notificación en `history_store` (JSONL en el XDG data home).

        Los favicons de los navegadores viven en /tmp y mueren con la sesión que
        los creó: se COPIAN al directorio propio para que el replay muestre "cómo
        se veía X app tal cual".

        Claves `avatar_file`/`banner_file` (esquema de persistencia ya escrito en
        disco, ver `history_store`): NO se renombran al vocabulario del layout
        ("imagen izquierda") o el historial viejo queda huérfano."""
        try:
            image_left_file = None
            if image_left_path:
                image_left_file = history_store.copy_icon(nid, image_left_path, "avatar")
            elif app_icon_file:
                image_left_file = history_store.copy_icon(nid, app_icon_file, "avatar")
            if not image_left_file and image_data:
                png = _image_data_to_png(image_data)
                if png:
                    image_left_file = history_store.write_icon(nid, png, "avatar")
            banner_file = None
            if banner_path:
                banner_file = history_store.copy_icon(nid, banner_path, "banner")
            history_store.append({
                "id": nid,
                "timestamp": time.time(),
                "app_name": app_name,
                "app_icon": app_icon,
                "summary": summary,
                "body": body,
                "actions": list(actions) if actions else [],
                "hints": {k: plano for k, v in hints.items()
                              if (plano := _hint_para_historial(v)) is not None},
                "expire_timeout": expire_timeout,
                "sender": sender,
                "url": url or "",
                "duration": duration,
                "avatar_file": image_left_file,
                "banner_file": banner_file,
            })
        except Exception:
            pass  # best-effort: un fallo de disco nunca puede romper Notify

    def _stack_offsets(self):
        """Offset vertical (px) de cada popup activo, en orden de pila.

        Es la suma de las alturas REALES de las cards de arriba + el gap entre
        ellas: la altura de cada uno se pide en el momento, así el offset ya
        incluye cualquier cambio de alto reciente (expandir/contraer, re-wrap por
        hover). Con un índice y la altura propia (`índice × (alto + gap)`) las
        cards solapaban en cuanto sus alturas diferían — spec `toast-stack`.
        """
        offsets, offset = [], 0
        for _, p in self._active:
            offsets.append(offset)
            offset += p.stack_height() + self.STACK_GAP
        return offsets

    def _stack_bottom(self):
        """Offset donde termina la pila (para ubicar el badge debajo)."""
        if not self._active:
            return 0
        return (sum(p.stack_height() for _, p in self._active)
                + self.STACK_GAP * len(self._active))

    def _sync_badge(self):
        """Muestra/oculta el badge de pendientes según el estado de la cola."""
        # El atajo «N no leídas» de cada card también sigue la cola viva: si
        # no, el primer toast sigue mostrando el conteo que tenía al nacer.
        for _nid, popup in self._active:
            try:
                popup.set_pending_count(len(self._pending))
            except Exception:
                pass
        if self._badge is None:
            try:
                self._badge = _PendingBadge(self._corner)
            except Exception:
                return   # headless / sin layer-shell: el badge es cosmético
        self._badge.update(len(self._pending),
                           self._stack_bottom() + self.STACK_GAP)

    def _reflow_stack(self):
        """Re-flowea TODA la pila con los offsets de `_stack_offsets`.

        Se llama al mostrar, al cerrar y al cambiar de alto cualquier card (el
        popup avisa por `on_resized`): en los tres casos las cards de abajo
        pueden haber cambiado de alto y necesitan su hueco recalculado para no
        solaparse.
        """
        for offset, (_, p) in zip(self._stack_offsets(), self._active):
            p.set_stack_margin(offset)
        # El badge cuelga del final de la pila: si una card cambió de alto,
        # reposicionarlo también (spec `toast-badge-pendientes`).
        self._sync_badge()

    def _show_popup(self, nid, kwargs):
        # El atajo "N no leídas" refleja la cola RESTANTE (el actual ya está
        # saliendo) y abre el centro, que la traspasa a la sección Sin leer.
        kwargs = dict(kwargs)
        kwargs["pending_count"] = len(self._pending)
        kwargs["on_open_center"] = self._open_center
        popup = ToastWindow(**kwargs)
        idx = len(self._active)
        # Stagger del auto-close: la posición 0 mantiene su duration base; las
        # siguientes suman un holdback creciente (idx * CLOSE_STAGGER_MS) para no
        # vencer todas a la vez cuando llegan en burst. La posición 0 NO se
        # modifica para preservar el default del server (6000ms) en el caso
        # aislado. Los popups persistentes (duration=0) no aplican holdback.
        if popup.duration > 0 and idx > 0:
            popup.duration += idx * self.CLOSE_STAGGER_MS
        # La pila se re-flowea con cada resize de este card (spec `toast-stack`):
        # sin esto, expandir "Ver más" deja a los de abajo con el margen viejo.
        popup.on_resized = self._reflow_stack
        # El hueco se reserva ANTES de MAPEAR: `prepare()` crea la superficie y
        # la commitea con el offset que tenga puesto, así que si se entra a la
        # pila después de mapear, el primer frame aparece encima del toast de
        # arriba (el que "la tapa"). `set_stack_margin` sin window todavía solo
        # guarda el valor, y `_build_ui` → `_apply_margins` lo usa al crear la
        # superficie: el primer frame ya llega en su hueco (spec `toast-stack`,
        # "Un toast que entra no tapa al que ya estaba").
        self._active.append((nid, popup))
        popup.set_stack_margin(self._stack_offsets()[-1])
        try:
            popup.prepare()
        except Exception:
            # prepare() roto (sin display, sin layer-shell): liberar el hueco
            # YA reservado o el slot queda fugado y dos notificaciones así
            # mudean el daemon de por vida (auditoría #2).
            self._active = [(aid, p) for aid, p in self._active if aid != nid]
            self._notifications.pop(nid, None)
            self._dedup = {k: v for k, v in self._dedup.items() if v[0] != nid}
            self._emit_closed(nid, "dbus-close")
            return
        self._reflow_stack()

    def _drenar_cola(self):
        """Si quedó un hueco en la pila, deja entrar a la primera de la cola.

        La siguiente en entrar es la primera en LLEGAR (FIFO, sin reordenar por
        `urgency` — spec `toast-orden-llegada`). Lo comparten los DOS caminos de
        cierre: el explícito (`_close_id`: cierre del usuario, replaces_id,
        dedup) y el vencimiento por timer (`_on_closed`).
        """
        if self._paused:
            return
        if self._pending and len(self._active) < self.MAX_VISIBLE:
            nid2, qk2, _ = self._pending.pop(0)
            self._show_popup(nid2, qk2)
            self._ensure_pump()
            self._sync_badge()

    def _close_id(self, nid, source="dbus-close"):
        """Cierre explícito por id. `source` es la fuente simbólica del
        contrato ("dbus-close" desde el bus; None = silencio para
        replaces/dedup). Un toast visible emite por el callback de su popup
        (_on_closed); uno todavía EN COLA no tiene popup, así que emite acá
        o la app que lo cerró se queda esperando la señal (spec
        `contrato-dbus`)."""
        if nid in self._unread:
            # Ya no está en la cola: la app que cierra la notificación merece
            # su NotificationClosed igual (razón 3 si vino del bus).
            self.resolve_unread(nid, source=source)
            return
        en_cola = any(qid == nid for qid, _, _ in self._pending)
        for i, (aid, popup) in enumerate(self._active):
            if aid == nid:
                popup._close(source)
                break
        self._pending = [(qid, qk, q) for qid, qk, q in self._pending if qid != nid]
        # Reflow inmediato: remover de _active y re-posicionar el stack AHORA
        # (no depender del callback del popup, que puede no dispararse en
        # algunos paths de cierre). Esto garantiza que las toasts restantes
        # suban a llenar el hueco y las que esperaban en _pending aparezcan.
        self._active = [(aid, p) for aid, p in self._active if aid != nid]
        self._notifications.pop(nid, None)
        # Sincroniza la tabla de dedup: si el toast que se cierra era el último
        # portador de una clave, esa entrada queda libre para el próximo contenido.
        self._dedup = {k: v for k, v in self._dedup.items() if v[0] != nid}
        self._reflow_stack()
        self._drenar_cola()
        self._sync_badge()
        if en_cola:
            self._emit_closed(nid, source)

    def _on_action_invoked(self, nid, action_key=None):
        info = self._notifications.get(nid, {})
        actions = info.get("actions", [])
        url = info.get("url", "")

        # BUG-2: emitir la key REAL del sender, no "default" inventada.
        # DIRIGIDO al sender (no broadcast None): la spec freedesktop manda que
        # ActionInvoked vaya a la conexion que emitio Notify. Chromium/Brave solo
        # re-enfoca la PWA/tab si recibe la señal en su propia conexion.
        # Con action_key (click en un BOTON, spec toast-acciones) se emite ESA
        # key directa; None = click del cuerpo → la default como siempre.
        action_key = action_key or _pick_action_key(actions)
        sender = info.get("sender", "") or None

        if action_key and self._dbus_bus:
            try:
                self._dbus_bus.emit_signal(
                    sender, "/org/freedesktop/Notifications",
                    "org.freedesktop.Notifications", "ActionInvoked",
                    GLib.Variant("(us)", (nid, action_key)),
                )
            except Exception:
                pass

        # El click NO lanza ventanas de la app (evita abrir navegadores a lo loco).
        # Regla (mutuamente excluyente, keyeada en la action INVOCADA):
        #   - SI se invocó una action (default real o botón): ActionInvoked y
        #     YA — el sender se activa solo. NUNCA xdg-open en ese caso ->
        #     evita doble-abierto.
        #   - SIN action invocada (sin default): xdg-open de la URL si existe
        #     (apps nativas que no manejan ActionInvoked); sin URL, solo cierra.
        # Jamas abrir urls a la maquina local/red privada (ver _is_local_url).
        # Es la ultima linea de defensa: ni siquiera con PWA borra esto.
        if url and _is_local_url(url):
            url = ""
        if url and not action_key:
            _open_url(url)

        # Cierre inmediato del popup visual con fuente "action": su callback
        # dispara _on_closed, que emite NotificationClosed razón 2 — DESPUÉS
        # del ActionInvoked de arriba (orden fijo del spec `contrato-dbus`).
        for aid, popup in list(self._active):
            if aid == nid:
                popup._close("action")
                break

    def _on_closed(self, nid, source="timeout"):
        """Cierre de un popup vivo (timer por defecto; la UI pasa "user"
        desde la franja/teclado y "action" desde el click).

        Además de limpiar el dict hay que re-flowear la pila y darle el hueco a
        la primera de la cola: sin eso, con la pila llena las pendientes esperan
        para siempre (nadie más agenda el drenado) y los toasts de abajo quedan
        con el hueco del que venció (spec `toast-stack`).

        La emisión del contrato vive acá (único trazado): fuente → razón en
        _RAZONES; fuente None = silencio.
        """
        self._notifications.pop(nid, None)
        self._active = [(aid, p) for aid, p in self._active if aid != nid]
        # Limpieza de dedup igual que _close_id: el path de timer también
        # saca al portador, o el dict crece una entrada por contenido único
        # en un daemon de semanas (leak lento, auditoría #6).
        self._dedup = {k: v for k, v in self._dedup.items() if v[0] != nid}
        self._reflow_stack()
        self._drenar_cola()
        self._sync_badge()
        self._emit_closed(nid, source)

    def _emit_closed(self, nid, source):
        """Emite NotificationClosed según la fuente simbólica (None = silencio)."""
        reason = _reason_for(source)
        if reason is not None and self._dbus_bus:
            self._dbus_bus.emit_signal(
                None, "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications", "NotificationClosed",
                GLib.Variant("(uu)", (nid, reason)),
            )

class NotificationDaemon:
    def __init__(self, corner="top-right"):
        self._corner = corner
        self._manager = NotificationManager(corner)
        self._manager.set_open_center(self._open_center)
        self._bus = None
        self._loop = None
        self._owned = False
        self._retry_pending = False
        self._aviso_perdida = False
        self._systray = None
        self._center = None

    def _on_bus_acquired(self, conn, name):
        node = Gio.DBusNodeInfo.new_for_xml(NOTIFICATIONS_XML)
        conn.register_object(
            "/org/freedesktop/Notifications",
            node.interfaces[0],
            self._handle_method_call,
            self._handle_get_property,
            None,
        )
        self._bus = conn
        self._manager.set_dbus(conn)

    def _handle_method_call(self, conn, sender, obj_path, iface_name, method_name, params, invocation):
        if method_name == "Notify":
            app_name, replaces_id, app_icon, summary, body, actions, hints, timeout = params
            nid = self._manager.notify(
                app_name=app_name, app_icon=app_icon,
                summary=summary, body=body,
                actions=actions, hints=hints,
                expire_timeout=timeout, replaces_id=replaces_id,
                sender=sender,
            )
            invocation.return_value(GLib.Variant("(u)", (nid,)))
        elif method_name == "CloseNotification":
            nid = params[0]
            self._manager._close_id(nid)
            invocation.return_value(None)
        elif method_name == "GetCapabilities":
            # caps honestas (spec toast-acciones): "actions" ahora SE RINDE
            # (fila de botones renderizada) y "action-icons" es real (hint →
            # icono del tema por key, con fallback a label). "sound" NO se
            # anuncia: los hints sound-* se siguen ignorando.
            # "body-hyperlinks" tampoco: el <a href> se aplanan a label plano
            # y el click usa la URL única extraída (spec `body-hyperlinks`
            # de ausencia — se construyó el por-región y se revirtió, ver
            # history d64ce38).
            caps = ["actions", "action-icons", "body", "body-markup",
                    "icon-static", "persistence"]
            invocation.return_value(GLib.Variant("(as)", (caps,)))
        elif method_name == "GetServerInformation":
            invocation.return_value(GLib.Variant("(ssss)", (
                APP_NAME, VENDOR, VERSION, SPEC_VERSION,
            )))

    def _handle_get_property(self, conn, sender, obj_path, iface_name, prop_name):
        raise GLib.GError(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_FOUND, "no props")

    def _on_name_acquired(self, conn, name):
        if self._aviso_perdida:
            print("verdantis: recuperé %s" % name, file=sys.stderr, flush=True)
        self._aviso_perdida = False
        self._owned = True

    def _on_name_lost(self, conn, name):
        self._owned = False
        if not self._aviso_perdida:
            # Sin este aviso, perder el bus es una falla total y silenciosa:
            # el proceso sigue vivo, con bandeja, sin recibir notificaciones.
            print("verdantis: perdí %s (otro daemon lo tomó); reintento cada %d s"
                  % (name, REINTENTO_BUS_S), file=sys.stderr, flush=True)
        self._aviso_perdida = True
        self._programar_reintento()

    def _programar_reintento(self):
        if self._retry_pending:
            return
        self._retry_pending = True
        GLib.timeout_add_seconds(REINTENTO_BUS_S, self._reintentar_nombre)

    def _reintentar_nombre(self):
        self._retry_pending = False
        if self._owned or self._bus is None:
            return False
        # Sobre la conexión viva: `bus_own_name` volvería a llamar
        # `_on_bus_acquired` y registraría el mismo object path dos veces.
        Gio.bus_own_name_on_connection(
            self._bus, _NOMBRE_BUS, Gio.BusNameOwnerFlags.NONE,
            self._on_name_acquired, self._on_name_lost)
        return False

    # ── bandeja (StatusNotifierItem) y centro de historial ──────────────

    def _show_center(self):
        try:
            if self._center is None:
                from notification_center import CenterWindow
                self._center = CenterWindow(manager=self._manager)
            self._center.show()
        except Exception:
            # Si el centro no se puede abrir, no dejar el pump pausado para
            # siempre: los toasts tienen que seguir saliendo.
            self._manager.resume_pump()
            raise
        return False              # GLib.idle_add: correr una sola vez

    def _open_center(self):
        # Pausar YA: el click del toast cierra esa card y `_close_id` drenaría
        # la cola antes de que el idle abra el centro (un toast alcanzaría a
        # salir y se perdería el traspaso a "sin leer").
        self._manager.pause_pump()
        # El click de la bandeja llega en medio de una llamada D-Bus: crear la
        # ventana ahí adentro deja el mensaje sin responder. Se difiere al loop.
        GLib.idle_add(self._show_center)

    def _clear_history(self):
        try:
            history_store.clear()
        except Exception:
            pass
        if self._center is not None:
            GLib.idle_add(self._refresh_center)

    def _refresh_center(self):
        self._center.refresh()
        return False

    def run(self):
        Gio.bus_own_name(
            Gio.BusType.SESSION,
            _NOMBRE_BUS,
            Gio.BusNameOwnerFlags.NONE,
            self._on_bus_acquired,
            self._on_name_acquired,
            self._on_name_lost,
        )
        self._loop = GLib.MainLoop()
        from systray import TrayIcon
        self._systray = TrayIcon(
            on_open=self._open_center,
            on_clear=self._clear_history,
            unread_count=self._manager.unread_count,
        )
        self._systray.start()       # best-effort: sin systray sigue sin bandeja
        self._loop.run()

    def stop(self):
        if self._loop:
            self._loop.quit()


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Daemon de notificaciones Wayland (DBus)")
    parser.add_argument("--corner", default="top-right",
                        choices=["top-right", "top-left", "bottom-right", "bottom-left"])
    args = parser.parse_args()

    daemon = NotificationDaemon(corner=args.corner)

    try:
        daemon.run()
    except KeyboardInterrupt:
        daemon.stop()


if __name__ == "__main__":
    main()
