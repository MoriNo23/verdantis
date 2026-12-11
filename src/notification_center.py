"""Centro de notificaciones: historial + notificaciones sin leer.

Reemplaza lo que hacía el applet de la bandeja de Plasma, que solo puede listar
el modelo de SU daemon (`NotificationManager.Server`): mientras Verdantis es
dueño de `org.freedesktop.Notifications`, ese servidor es inválido y el applet
muestra "no disponible". Acá la data es la nuestra (`history.jsonl`) y la cola
de pendientes del daemon.

Este módulo expone:
- `card_fields(record, now)`: el registro crudo → textos de la tarjeta.
- `menu_items(unread=0)`: items del menú de la bandeja (ids estables).
- `CenterWindow`: la ventana GTK4 con tres densidades y acciones.
"""
import html
import os
import re
import subprocess
import time

_BODY_MAX = 200
_LIMIT = 100

# (action, label) — el orden es el del menú y el índice + 1 es el id DBusMenu.
_MENU = (
    ("open", "Abrir historial"),
    ("clear", "Limpiar historial"),
)

_FORMATOS = ("comfort", "compact", "detail")
_MODO_DEFAULT = "comfort"

_CSS_PUESTO = False


def _relativo(ts, now):
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return ""
    delta = max(0, int(now) - ts)
    if delta < 60:
        return "ahora"
    if delta < 3600:
        return "hace %d min" % (delta // 60)
    if delta < 86400:
        return "hace %d h" % (delta // 3600)
    if delta < 86400 * 7:
        dias = delta // 86400
        return "ayer" if dias == 1 else "hace %d días" % dias
    return time.strftime("%d/%m/%Y", time.localtime(ts))


def _texto_plano(texto):
    """Markup/HTML → texto visible (el panel no interpreta markup ajeno)."""
    texto = re.sub(r"<[^>]+>", " ", texto or "")
    return html.unescape(texto)


def card_fields(record, now=None):
    """Registro del historial → textos de una tarjeta del centro."""
    if now is None:
        now = time.time()
    record = record or {}
    body = _texto_plano(record.get("body") or "")
    try:
        from toast_window import _strip_urls
        body = _strip_urls(body)
    except Exception:
        pass
    body = " ".join(body.split())[:_BODY_MAX]
    app = (record.get("app_name") or "").strip() or "?"
    title = (record.get("summary") or "").strip() or app
    return {
        "app": app,
        "title": title,
        "body": body,
        "when": _relativo(record.get("timestamp"), now),
        "url": record.get("url") or "",
        "id": record.get("id"),
        "actions": record.get("actions") or [],
        "unread": bool(record.get("unread")),
    }


def menu_items(unread=0):
    """Items del menú de la bandeja, con ids estables (1..N)."""
    items = []
    for i, (action, label) in enumerate(_MENU):
        if action == "open" and unread:
            label = "%s (%d sin leer)" % (label, unread)
        items.append({"id": i + 1, "label": label, "action": action})
    return items


def _records_recientes(limit):
    try:
        import history_store
        return list(reversed(history_store.read()))[:limit]
    except Exception:
        return []


def _css():
    """CSS del centro: fondo oscuro, acento de marca y foco visible."""
    from app_info import DEFAULT_ACCENT
    from toast_window import _CARD_BG_HEX, _CARD_RADIUS
    acc = DEFAULT_ACCENT
    card = _CARD_BG_HEX
    radio = _CARD_RADIUS
    return """
.center-window { background: #14151c; color: #cdd6f4; }
.center-topbar { background-image: linear-gradient(180deg, #1a1b26, #171822);
  border-bottom: 1px solid #242533; }
.center-brand { background: %(acc)s; border-radius: 50%%; min-width: 8px;
  min-height: 8px; }
.center-title { font-weight: 700; font-size: 15px; }
.center-count { color: #7f849c; font-size: 11px; font-weight: 600; }
.center-icon-btn { background: transparent; border: none; color: #a6adc8;
  padding: 5px; border-radius: 8px; }
.center-icon-btn:hover { background: #262736; color: #cdd6f4; }
.center-toolbar { background: #14151c; border-bottom: 1px solid #1e1f2a; }
.center-chip { background: transparent; color: #a6adc8; border-radius: 8px;
  padding: 4px 10px; font-size: 11.5px; font-weight: 600; }
.center-chip:hover { background: #20212e; color: #cdd6f4; }
.center-chip.active { background: #263238; color: %(acc)s; }
.center-switch { background: #1b1c27; border: 1px solid #262736;
  border-radius: 9px; padding: 2px; }
.center-switch button { background: transparent; color: #9399b2;
  border-radius: 7px; padding: 4px 9px; font-size: 11px; }
.center-switch button:hover { color: #cdd6f4; background: #242533; }
.center-switch button.active { background: #2b2d3c; color: #cdd6f4; }
.center-list { background: transparent; }
.center-scroll { background: #14151c; }
.center-row-compact { border-bottom: 1px solid #1e1f2a; }
.center-row-compact:hover { background: #1b1c27; }
.center-row-comfort { background: %(card)s; border: 1px solid #262736;
  border-radius: %(radio)dpx; margin: 4px 14px; }
.center-row-comfort:hover { background: #20212e; border-color: #313244; }
.center-row-master { border-radius: 8px; margin: 2px 6px; }
.center-row-master:hover { background: #1b1c27; }
.center-row-master.active { background: #263238; }
.center-avatar { border-radius: 9px; }
.center-placeholder { background: #313244; border-radius: 9px; color: #a6adc8;
  font-weight: 800; }
.center-placeholder-text { color: #cdd6f4; font-weight: 800; font-size: 13px; }
.center-dot { background: %(acc)s; border-radius: 3px; min-width: 6px;
  min-height: 6px; }
.center-dot-pending { background: #f9e2af; border-radius: 3px; min-width: 6px;
  min-height: 6px; }
.center-app { color: #9399b2; font-size: 9.5px; font-weight: 700; }
.center-when { color: #6c7086; font-size: 10px; }
.center-row-title { font-weight: 700; font-size: 12.5px; color: #cdd6f4; }
.center-row-title.unread { color: #f5f5fa; }
.center-snippet { color: #9399b2; font-size: 11.5px; }
.center-snippet.unread { color: #bac2de; }
.center-pill { border-radius: 99px; padding: 1px 7px; font-size: 9px;
  font-weight: 700; }
.center-pill-unread { background: #3a3324; color: #f9e2af;
  border: 1px solid #51452b; }
.center-actions { opacity: 0.6; }
.center-row-comfort:hover .center-actions { opacity: 1; }
.center-btn { background: #262736; border: 1px solid #313244; color: #cdd6f4;
  border-radius: 7px; padding: 3px 9px; font-size: 10.5px; font-weight: 600; }
.center-btn:hover { background: #313244; }
.center-btn-primary { background: %(acc)s; color: #0b1314; border-color: %(acc)s;
  font-weight: 700; }
.center-btn-primary:hover { background: #9be3dc; }
.center-btn-danger { color: #f38ba8; border-color: #4a2b35; }
.center-btn-danger:hover { background: #3a2028; }
.center-pane { background: #101118; }
.center-detail-title { font-size: 19px; font-weight: 800; color: #f5f5fa; }
.center-detail-body { font-size: 12.5px; color: #bac2de; }
.center-detail-app { color: %(acc)s; font-size: 10px; font-weight: 700; }
.center-code { background: #1e1f2a; border: 1px solid #313244;
  border-radius: 9px; padding: 10px 14px; color: %(acc)s;
  font-family: "DejaVu Sans Mono", monospace; font-size: 22px;
  font-weight: 700; }
.center-meta { color: #6c7086; font-size: 10px; }
.center-empty-title { color: #cdd6f4; font-size: 14px; font-weight: 700; }
.center-empty-body { color: #7f849c; font-size: 11.5px; }
.center-link { color: %(acc)s; font-size: 10.5px; }
.center-rule { background: #242533; min-height: 1px; }
button:focus { outline: 2px solid %(acc)s; outline-offset: -2px; }
""" % {"acc": acc, "card": card, "radio": radio}


# ── helpers de widgets ───────────────────────────────────────────────────

def _label(texto, css, *, xalign=0.0, wrap=False, lines=0, ellipsize=True):
    from gi.repository import Gtk, Pango
    lbl = Gtk.Label(label=texto or "")
    lbl.set_xalign(xalign)
    lbl.add_css_class(css)
    if wrap:
        lbl.set_wrap(True)
        lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        if lines:
            lbl.set_lines(lines)
    if ellipsize:
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
    return lbl


def _box(orient="h", spacing=0, **margins):
    from gi.repository import Gtk
    box = Gtk.Box(
        orientation=Gtk.Orientation.HORIZONTAL if orient == "h"
        else Gtk.Orientation.VERTICAL,
        spacing=spacing)
    for lado, valor in margins.items():
        getattr(box, "set_margin_" + lado)(valor)
    return box


def _boton(texto=None, icono=None, tooltip=None, css=None):
    from gi.repository import Gdk, Gtk
    btn = Gtk.Button()
    contenido = _box("h", 6)
    if icono:
        # Iconos de Lucide (vendorizados): las acciones quedan sin letras.
        from toast_helpers import _lucide_icon
        pb = _lucide_icon(icono, 14)
        img = (Gtk.Image.new_from_paintable(Gdk.Texture.new_for_pixbuf(pb))
               if pb else Gtk.Image.new_from_icon_name("image-missing"))
        img.set_pixel_size(14)
        contenido.append(img)
    if texto:
        contenido.append(Gtk.Label(label=texto))
    btn.set_child(contenido)
    if tooltip:
        btn.set_tooltip_text(tooltip)
    if css:
        btn.add_css_class(css)
    return btn


def _abrir_url(url):
    if not url:
        return
    try:
        subprocess.Popen(["xdg-open", url],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _host(url):
    try:
        from urllib.parse import urlparse
        return urlparse(url).netloc or ""
    except Exception:
        return ""


class CenterWindow:
    """Centro de notificaciones: historial + cola traspasada a "sin leer".

    Se crea bajo demanda (al activar la bandeja) y se oculta al cerrarla. Al
    abrirse, el daemon traspasa la cola pendiente a `unread` y pausa el pump:
    lo que esperaba como toast se maneja acá, sin desfilar por la pantalla.
    """

    _modo = _MODO_DEFAULT

    def __init__(self, manager=None, limit=_LIMIT):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gtk, Gdk
        self._Gtk = Gtk
        self._Gdk = Gdk
        self._manager = manager
        self._limit = limit
        self._filter = "all" if manager is None else "unread"
        self._selected = None
        self._all = []
        self._rows = []
        self._ever_shown = False
        self._icon_cache = {}
        self._paned = None
        self._detalle = None
        self._css_once()

        self._win = Gtk.Window(title="Notificaciones")
        self._win.add_css_class("center-window")
        self._win.set_default_size(860, 660)
        self._win.set_resizable(True)
        self._win.connect("close-request", self._on_close)
        esc = Gtk.EventControllerKey.new()
        esc.connect("key-pressed", self._on_key)
        self._win.add_controller(esc)

        raiz = _box("v")
        raiz.append(self._topbar())
        raiz.append(self._toolbar())
        self._scroll = Gtk.ScrolledWindow()
        self._scroll.set_vexpand(True)
        self._scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroll.add_css_class("center-scroll")
        raiz.append(self._scroll)
        self._win.set_child(raiz)
        self.refresh()

    # ── chrome ───────────────────────────────────────────────────────────

    def _css_once(self):
        global _CSS_PUESTO
        if _CSS_PUESTO:
            return
        from gi.repository import Gtk
        display = self._Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_string(_css())
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        _CSS_PUESTO = True

    def _topbar(self):
        Gtk = self._Gtk
        barra = _box("h", 8, top=10, bottom=8, start=16, end=10)
        barra.add_css_class("center-topbar")
        punto = Gtk.Box()
        punto.add_css_class("center-brand")
        punto.set_size_request(8, 8)
        punto.set_valign(Gtk.Align.CENTER)
        barra.append(punto)
        titulo = _label("Notificaciones", "center-title")
        barra.append(titulo)
        self._conteo = _label("", "center-count")
        barra.append(self._conteo)
        relleno = Gtk.Box()
        relleno.set_hexpand(True)
        barra.append(relleno)
        self._btn_todas = _boton(
            icono="check-check", tooltip="Marcar todas como leídas",
            css="center-icon-btn")
        self._btn_todas.connect("clicked", self._on_marcar_todas)
        barra.append(self._btn_todas)
        self._btn_limpiar = _boton(
            icono="trash-2", tooltip="Limpiar historial",
            css="center-icon-btn")
        self._btn_limpiar.connect("clicked", self._on_clear)
        barra.append(self._btn_limpiar)
        return barra

    def _toolbar(self):
        Gtk = self._Gtk
        barra = _box("h", 8, top=8, bottom=8, start=16, end=16)
        barra.add_css_class("center-toolbar")
        self._chip_sin_leer = _boton(css="center-chip")
        self._chip_sin_leer.connect("clicked", lambda _b: self._set_filter("unread"))
        barra.append(self._chip_sin_leer)
        self._chip_todas = _boton(css="center-chip")
        self._chip_todas.connect("clicked", lambda _b: self._set_filter("all"))
        barra.append(self._chip_todas)
        relleno = Gtk.Box()
        relleno.set_hexpand(True)
        barra.append(relleno)
        caja = _box("h", 0)
        caja.add_css_class("center-switch")
        self._botones_modo = {}
        for modo, icono, texto in (
                ("compact", "list", "Compacto"),
                ("comfort", "layout-grid", "Cómodo"),
                ("detail", "columns-2", "Detalle")):
            btn = _boton(texto=texto, icono=icono)
            btn.connect("clicked", lambda _b, m=modo: self._set_modo(m))
            caja.append(btn)
            self._botones_modo[modo] = btn
        barra.append(caja)
        return barra

    def _sync_chrome(self, unread):
        total = len(self._all)
        self._conteo.set_text(
            "sin notificaciones" if not total
            else "%d notificaci%s" % (total, "ón" if total == 1 else "ones"))
        self._chip_sin_leer.set_child(
            _label("Sin leer %d" % unread, "center-chip-label"))
        self._chip_todas.set_child(
            _label("Todas %d" % total, "center-chip-label"))
        for chip, activo in ((self._chip_sin_leer, self._filter == "unread"),
                             (self._chip_todas, self._filter == "all")):
            if activo:
                chip.add_css_class("active")
            else:
                chip.remove_css_class("active")
        for modo, btn in self._botones_modo.items():
            if modo == self._modo:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")
        self._btn_todas.set_sensitive(unread > 0)
        self._btn_todas.set_opacity(1.0 if unread else 0.4)

    # ── datos ────────────────────────────────────────────────────────────

    def refresh(self):
        unread = []
        if self._manager is not None:
            try:
                unread = list(self._manager.unread_items())
            except Exception:
                unread = []
        for rec in unread:
            rec["unread"] = True
        ids_sin_leer = {r.get("id") for r in unread}
        historial = [r for r in _records_recientes(self._limit)
                     if r.get("id") not in ids_sin_leer]
        self._all = unread + historial
        self._rows = unread if self._filter == "unread" else self._all
        self._sync_chrome(len(unread))
        self._render()

    def _fila_actual(self):
        for rec in self._rows:
            if rec.get("id") == self._selected:
                return rec
        return self._rows[0] if self._rows else None

    # ── render ───────────────────────────────────────────────────────────

    def _render(self):
        from gi.repository import Gtk
        self._paned = None
        self._detalle = None
        if not self._rows:
            self._scroll.set_child(self._empty())
            self._lista = None
            return
        if self._modo == "detail":
            self._render_detalle()
            return
        lista = Gtk.ListBox()
        lista.set_selection_mode(Gtk.SelectionMode.NONE)
        lista.add_css_class("center-list")
        lista.connect("row-activated", self._on_row_activated)
        for rec in self._rows:
            lista.append(
                self._fila_compacta(rec) if self._modo == "compact"
                else self._fila_comoda(rec))
        self._lista = lista
        self._scroll.set_child(lista)

    def _render_detalle(self):
        from gi.repository import Gtk
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_position(300)
        paned.set_wide_handle(True)
        paned.add_css_class("center-pane")
        inicial = self._fila_actual()
        self._selected = inicial.get("id") if inicial else None
        lista = Gtk.ListBox()
        lista.set_selection_mode(Gtk.SelectionMode.NONE)
        lista.add_css_class("center-list")
        lista.connect("row-activated", self._on_master_activated)
        for rec in self._rows:
            fila = self._fila_master(rec)
            if rec.get("id") == self._selected:
                fila.add_css_class("active")
            lista.append(fila)
        self._lista = lista
        maestro = Gtk.ScrolledWindow()
        maestro.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        maestro.set_child(lista)
        maestro.set_size_request(290, -1)
        self._detalle = Gtk.ScrolledWindow()
        self._detalle.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._detalle.set_child(self._pane(inicial) if inicial else self._empty())
        paned.set_start_child(maestro)
        paned.set_end_child(self._detalle)
        self._paned = paned
        self._scroll.set_child(paned)

    def _empty(self):
        Gtk = self._Gtk
        caja = _box("v", 8, top=60, bottom=40, start=40, end=40)
        caja.set_halign(Gtk.Align.CENTER)
        caja.set_valign(Gtk.Align.CENTER)
        from toast_helpers import _lucide_icon
        pb = _lucide_icon("check-check", 38, "#7f849c")
        icono = (Gtk.Image.new_from_paintable(
                     self._Gdk.Texture.new_for_pixbuf(pb))
                 if pb else Gtk.Image.new_from_icon_name("emblem-ok-symbolic"))
        icono.set_pixel_size(38)
        icono.add_css_class("center-meta")
        caja.append(icono)
        titulo = "Sin notificaciones" if self._filter == "all" else "Todo al día"
        cuerpo = ("Las notificaciones nuevas van a quedar archivadas acá."
                  if self._filter == "all"
                  else "No hay notificaciones sin leer. Las que esperan en la "
                       "cola aparecen acá cuando abrís la bandeja.")
        caja.append(_label(titulo, "center-empty-title", xalign=0.5))
        cuerpo_lbl = _label(cuerpo, "center-empty-body", xalign=0.5,
                            wrap=True, lines=3)
        cuerpo_lbl.set_justify(Gtk.Justification.CENTER)
        cuerpo_lbl.set_max_width_chars(46)
        caja.append(cuerpo_lbl)
        return caja

    # ── filas ────────────────────────────────────────────────────────────

    def _fila(self, rec, css):
        from gi.repository import Gtk
        fila = Gtk.ListBoxRow()
        fila.record = rec
        fila.add_css_class(css)
        fila.set_activatable(True)
        fila.set_focusable(True)
        return fila

    def _fila_compacta(self, rec):
        Gtk = self._Gtk
        c = card_fields(rec)
        fila = self._fila(rec, "center-row-compact")
        caja = _box("h", 10, top=8, bottom=8, start=16, end=16)
        caja.set_hexpand(True)
        caja.append(self._avatar(rec, 26))
        texto = _box("v", 1)
        texto.set_hexpand(True)
        titulo = _label(c["title"], "center-row-title")
        if c["unread"]:
            titulo.add_css_class("unread")
        texto.append(titulo)
        sub = c["app"]
        if c["body"]:
            sub += " · " + c["body"]
        texto.append(_label(sub, "center-snippet"))
        caja.append(texto)
        derecha = _box("v", 3)
        derecha.set_valign(Gtk.Align.CENTER)
        if c["unread"]:
            punto = Gtk.Box()
            punto.add_css_class("center-dot")
            punto.set_halign(Gtk.Align.END)
            derecha.append(punto)
        derecha.append(_label(c["when"], "center-when", xalign=1.0))
        caja.append(derecha)
        fila.set_child(caja)
        return fila

    def _fila_comoda(self, rec):
        Gtk = self._Gtk
        c = card_fields(rec)
        fila = self._fila(rec, "center-row-comfort")
        caja = _box("h", 12, top=11, bottom=11, start=14, end=14)
        caja.set_hexpand(True)
        caja.append(self._avatar(rec, 38))
        principal = _box("v", 4)
        principal.set_hexpand(True)
        arriba = _box("h", 6)
        arriba.append(_label(c["app"].upper(), "center-app"))
        if c["unread"]:
            arriba.append(_label("sin leer", "center-pill center-pill-unread"))
        relleno = Gtk.Box()
        relleno.set_hexpand(True)
        arriba.append(relleno)
        arriba.append(_label(c["when"], "center-when"))
        principal.append(arriba)
        titulo = _label(c["title"], "center-row-title")
        if c["unread"]:
            titulo.add_css_class("unread")
        principal.append(titulo)
        if c["body"]:
            snippet = _label(c["body"], "center-snippet", wrap=True, lines=2)
            if c["unread"]:
                snippet.add_css_class("unread")
            principal.append(snippet)
        acciones = self._acciones(rec, c)
        if acciones is not None:
            principal.append(acciones)
        caja.append(principal)
        fila.set_child(caja)
        return fila

    def _fila_master(self, rec):
        c = card_fields(rec)
        fila = self._fila(rec, "center-row-master")
        caja = _box("h", 9, top=8, bottom=8, start=8, end=10)
        caja.set_hexpand(True)
        if c["unread"]:
            punto = self._Gtk.Box()
            punto.add_css_class("center-dot")
            punto.set_valign(self._Gtk.Align.CENTER)
            caja.append(punto)
        else:
            hueco = self._Gtk.Box()
            hueco.set_size_request(6, 6)
            caja.append(hueco)
        caja.append(self._avatar(rec, 26))
        texto = _box("v", 1)
        texto.set_hexpand(True)
        titulo = _label(c["title"], "center-row-title")
        if c["unread"]:
            titulo.add_css_class("unread")
        texto.append(titulo)
        texto.append(_label("%s · %s" % (c["app"], c["when"]),
                            "center-when"))
        caja.append(texto)
        fila.set_child(caja)
        return fila

    def _acciones(self, rec, c):
        """Fila de acciones chica (comodidad); None si no hay ninguna."""
        from gi.repository import Gtk
        acciones = _box("h", 6, top=3)
        acciones.add_css_class("center-actions")
        if c["url"] or (c["unread"] and c["actions"]):
            btn = _boton(icono="arrow-up-right", tooltip="Abrir",
                         css="center-btn")
            btn.connect("clicked", lambda _b, r=rec: self._on_abrir(r))
            acciones.append(btn)
        codigo = self._codigo(rec)
        if codigo:
            btn = _boton(icono="copy", tooltip="Copiar código",
                         css="center-btn")
            btn.connect("clicked", lambda _b, r=rec, b=btn: self._copiar(r, b))
            acciones.append(btn)
        if c["unread"] and self._manager is not None:
            btn = _boton(icono="trash-2", tooltip="Descartar",
                         css="center-btn center-btn-danger")
            btn.connect("clicked", lambda _b, r=rec: self._descartar(r))
            acciones.append(btn)
        if not acciones.get_first_child():
            return None
        return acciones

    # ── detalle ─────────────────────────────────────────────────────────

    def _pane(self, rec):
        Gtk = self._Gtk
        c = card_fields(rec)
        caja = _box("v", 12, top=22, bottom=26, start=24, end=24)
        cab = _box("h", 12)
        cab.append(self._avatar(rec, 46))
        meta = _box("v", 4)
        meta.append(_label(c["app"].upper(), "center-detail-app"))
        fila_meta = _box("h", 7)
        fila_meta.append(_label(c["when"], "center-when"))
        if c["unread"]:
            fila_meta.append(_label("sin leer", "center-pill center-pill-unread"))
        meta.append(fila_meta)
        cab.append(meta)
        caja.append(cab)
        caja.append(_label(c["title"], "center-detail-title", wrap=True))
        if c["body"]:
            cuerpo = _label(c["body"], "center-detail-body", wrap=True)
            cuerpo.set_selectable(True)
            caja.append(cuerpo)
        codigo = self._codigo(rec)
        if codigo:
            caja.append(self._caja_codigo(rec, codigo))
        acciones = _box("h", 8, top=4)
        if c["url"] or (c["unread"] and c["actions"]):
            principal = _boton(icono="arrow-up-right", tooltip="Abrir",
                               css="center-btn center-btn-primary")
            principal.connect("clicked", lambda _b, r=rec: self._on_abrir(r))
            acciones.append(principal)
        if codigo:
            btn = _boton(icono="copy", tooltip="Copiar código",
                         css="center-btn")
            btn.connect("clicked", lambda _b, r=rec, b=btn: self._copiar(r, b))
            acciones.append(btn)
        if c["unread"] and self._manager is not None:
            btn = _boton(icono="trash-2", tooltip="Descartar",
                         css="center-btn center-btn-danger")
            btn.connect("clicked", lambda _b, r=rec: self._descartar(r))
            acciones.append(btn)
        caja.append(acciones)
        caja.append(self._rule())
        pie = _box("v", 2)
        host = _host(c["url"])
        if host:
            pie.append(_label(host, "center-link"))
        meta = "ID %s" % c["id"]
        if not c["unread"]:
            meta += " · archivada en el historial"
        pie.append(_label(meta, "center-meta"))
        caja.append(pie)
        relleno = Gtk.Box()
        relleno.set_vexpand(True)
        caja.append(relleno)
        return caja

    def _caja_codigo(self, rec, codigo):
        from gi.repository import Gtk
        etiqueta = _label(codigo, "center-code")
        etiqueta.set_halign(Gtk.Align.START)
        return etiqueta

    def _rule(self):
        regla = self._Gtk.Box()
        regla.add_css_class("center-rule")
        regla.set_hexpand(True)
        return regla

    def _avatar(self, rec, tam):
        Gtk = self._Gtk
        path = rec.get("icon_path")
        if not path:
            fname = rec.get("avatar_file")
            if fname:
                try:
                    import history_store
                    path = history_store.icon_path(fname)
                except Exception:
                    path = None
        if path and os.path.exists(path):
            img = Gtk.Image.new_from_file(path)
            img.set_pixel_size(tam)
            img.add_css_class("center-avatar")
            return img
        clave = rec.get("app_name") or rec.get("desktop_entry") or "?"
        if clave not in self._icon_cache:
            pix = None
            try:
                from toast_helpers import (_get_app_icon_from_desktop,
                                           _icon_from_theme)
                pix = _get_app_icon_from_desktop(
                    rec.get("app_name") or "", size=max(38, tam),
                    desktop_entry=rec.get("desktop_entry"))
                if not pix and rec.get("app_icon"):
                    pix = _icon_from_theme(rec["app_icon"], size=max(38, tam))
                if not pix:
                    from toast_helpers import _app_image_fallback
                    pix = _app_image_fallback(
                        rec.get("app_name") or "", max(38, tam),
                        rec.get("desktop_entry"))
            except Exception:
                pix = None
            self._icon_cache[clave] = pix
        pix = self._icon_cache.get(clave)
        if pix:
            try:
                from gi.repository import Gdk
                img = Gtk.Image.new_from_paintable(
                    Gdk.Texture.new_for_pixbuf(pix))
                img.set_pixel_size(tam)
                img.add_css_class("center-avatar")
                return img
            except Exception:
                pass
        inicial = ((rec.get("app_name") or "").strip()[:1] or "?").upper()
        caja = Gtk.Box()
        caja.set_size_request(tam, tam)
        caja.set_halign(Gtk.Align.FILL)
        caja.set_valign(Gtk.Align.CENTER)
        caja.set_hexpand(False)
        caja.add_css_class("center-placeholder")
        etiqueta = _label(inicial, "center-placeholder-text", xalign=0.5)
        etiqueta.set_halign(Gtk.Align.CENTER)
        etiqueta.set_valign(Gtk.Align.CENTER)
        etiqueta.set_hexpand(True)
        caja.append(etiqueta)
        return caja

    # ── acciones ─────────────────────────────────────────────────────────

    def _codigo(self, rec):
        try:
            from toast_helpers import _find_code
            return _find_code(rec.get("body") or "")
        except Exception:
            return None

    def _on_abrir(self, rec):
        if rec.get("unread") and self._manager is not None:
            try:
                self._manager.resolve_unread(rec.get("id"), activate=True)
            except Exception:
                pass
            self.refresh()
            return
        _abrir_url(rec.get("url") or "")

    def _descartar(self, rec):
        if self._manager is None:
            return
        try:
            self._manager.resolve_unread(rec.get("id"), source="user")
        except Exception:
            pass
        self.refresh()

    def _copiar(self, rec, boton):
        codigo = self._codigo(rec)
        if not codigo:
            return
        try:
            from toast_helpers import _copy_to_clipboard
            ok = _copy_to_clipboard(codigo)
        except Exception:
            ok = False
        if ok and boton is not None:
            from gi.repository import GLib
            original = boton.get_child()
            boton.set_child(_label("Copiado", "center-btn-label"))

            def restaurar():
                boton.set_child(original)
                return False

            GLib.timeout_add(1200, restaurar)

    def _on_marcar_todas(self, _btn):
        if self._manager is None:
            return
        for rec in list(self._manager.unread_items()):
            try:
                self._manager.resolve_unread(rec.get("id"), source="user")
            except Exception:
                pass
        self.refresh()

    def _on_clear(self, _btn):
        """Pide confirmación: el tacho está al lado de «marcar todas»."""
        dialogo = self._Gtk.AlertDialog(
            message="¿Limpiar el historial?",
            detail="Se borran las notificaciones archivadas y sus iconos. "
                   "Las no leídas se conservan.",
            buttons=["Cancelar", "Limpiar"],
            cancel_button=0,
            default_button=0,
        )
        dialogo.choose(self._win, None, self._confirmar_limpieza, None)

    def _confirmar_limpieza(self, dialogo, resultado, _datos=None):
        try:
            if dialogo.choose_finish(resultado) != 1:
                return
        except Exception:
            return
        try:
            import history_store
            history_store.clear()
        except Exception:
            pass
        self.refresh()

    def _set_filter(self, filtro):
        self._filter = filtro
        self.refresh()

    def _set_modo(self, modo):
        if modo not in _FORMATOS:
            return
        self._modo = modo
        type(self)._modo = modo
        self.refresh()

    # ── eventos ──────────────────────────────────────────────────────────

    def _on_row_activated(self, _lista, fila):
        self._selected = fila.record.get("id")
        self._set_modo("detail")

    def _on_master_activated(self, _lista, fila):
        self._selected = fila.record.get("id")
        for i in range(len(self._rows)):
            actual = self._lista.get_row_at_index(i)
            if actual is None:
                continue
            if actual.record.get("id") == self._selected:
                actual.add_css_class("active")
            else:
                actual.remove_css_class("active")
        if self._detalle is not None:
            self._detalle.set_child(self._pane(fila.record))

    def _on_key(self, _ctrl, keyval, _code, _state):
        if keyval == 0xFF1B:      # Escape
            self.hide()
            return True
        return False

    def _on_close(self, *_a):
        self.hide()
        return True               # no destruir: el daemon sigue vivo

    def show(self):
        if self._manager is not None:
            try:
                self._manager.take_unread()
            except Exception:
                pass
            if not self._ever_shown:
                self._filter = ("unread" if self._manager.unread_count()
                                else "all")
                self._ever_shown = True
        self.refresh()
        self._win.present()

    def hide(self):
        self._win.set_visible(False)
        if self._manager is not None:
            try:
                self._manager.resume_pump()
            except Exception:
                pass
