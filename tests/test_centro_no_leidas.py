"""Cola → "sin leer": lo que esperaba toast se maneja en el centro.

Cubre las dos mitades del flujo:
- el manager traspasa `_pending` a `_unread`, pausa el pump y emite el cierre
  del contrato cuando la notificación se abre/descarta;
- el centro (GTK) lista esas no leídas, cambia entre las tres densidades y
  delega el descarte al manager.
"""
import notification_center as nc
from test_contrato_dbus import _manager_headless


def _notify(m, i, **extra):
    return m.notify(app_name="Brave", app_icon="", summary="Aviso %d" % i,
                    body="cuerpo %d" % i, actions=[], hints={"transient": True},
                    expire_timeout=5000, **extra)


def _rec(nid, **kw):
    base = {
        "id": nid, "timestamp": 1_700_000_000, "app_name": "Brave",
        "summary": "Aviso %d" % nid, "body": "cuerpo %d" % nid,
        "url": "", "actions": [], "unread": True,
    }
    base.update(kw)
    return base


class _FakeManager:
    def __init__(self, unread=None):
        self.unread = list(unread or [])
        self.resolved = []
        self.paused = False
        self.taken = 0

    def take_unread(self):
        self.taken += 1
        return self.unread_items()

    def unread_items(self):
        return list(self.unread)

    def unread_count(self):
        return len(self.unread)

    def resolve_unread(self, nid, source="user", activate=False):
        self.resolved.append((nid, source, activate))
        self.unread = [r for r in self.unread if r.get("id") != nid]
        return True

    def resume_pump(self):
        self.paused = False


# ── manager: traspaso y cierre ───────────────────────────────────────────

def test_take_unread_vacia_la_cola_y_pausa_el_pump():
    m = _manager_headless()
    for i in range(3):
        _notify(m, i)
    assert len(m._pending) == 3

    entradas = m.take_unread()

    assert len(entradas) == 3
    assert m._pending == []
    assert m.unread_count() == 3
    assert m.unread_items()[0]["summary"] == "Aviso 0"
    assert m.unread_items()[0]["unread"] is True
    assert m._paused is True


def test_pump_pausado_no_muestra_toasts():
    m = _manager_headless()
    for i in range(2):
        _notify(m, i)
    m.take_unread()
    _notify(m, 9)
    m._pump()
    assert m._active == []


def test_show_popup_inyecta_conteo_restante_y_callback_al_centro():
    from unittest.mock import MagicMock, patch
    import daemon
    m = _manager_headless()
    cb = lambda: None
    m.set_open_center(cb)
    for i in range(2):
        _notify(m, i)
    nid, kwargs, _ = m._pending.pop(0)   # la actual ya salió; queda 1
    fake = MagicMock()
    fake.duration = 0
    fake.stack_height.return_value = 100
    with patch.object(daemon, "ToastWindow", return_value=fake) as TW:
        daemon.NotificationManager._show_popup(m, nid, kwargs)
    pasado = TW.call_args.kwargs
    assert pasado["pending_count"] == 1
    assert pasado["on_open_center"] is cb

    assert len(m._pending) == 1


def test_sync_badge_actualiza_el_conteo_de_los_toasts_visibles():
    """El pill no puede quedar con el conteo que tenía la card al nacer."""
    from unittest.mock import MagicMock
    m = _manager_headless()
    m._badge = MagicMock()
    fake = MagicMock()
    fake.stack_height.return_value = 100
    m._active = [(1, fake)]
    m._pending = [(2, {}, 1), (3, {}, 1)]

    m._sync_badge()

    fake.set_pending_count.assert_called_once_with(2)


def test_take_unread_cierra_los_toasts_que_estaban_visibles():
    """El centro es una ventana normal: un toast layer-shell quedaría encima."""
    m = _manager_headless()
    _notify(m, 0)
    m._pump()
    assert len(m._active) == 1
    m.take_unread()
    assert m._active == []


def test_resolve_unread_emite_cierre_razon_2():
    m = _manager_headless()
    nid = _notify(m, 0)
    m.take_unread()
    m.resolve_unread(nid, source="user")
    assert m.unread_count() == 0
    assert nid not in m._notifications
    senal = m._dbus_bus.emitted[-1]
    assert senal[3] == "NotificationClosed"
    assert senal[4].unpack() == (nid, 2)


def test_close_notification_sobre_no_leida_emite_razon_3():
    m = _manager_headless()
    nid = _notify(m, 0)
    m.take_unread()
    m._close_id(nid, source="dbus-close")
    assert m.unread_count() == 0
    assert m._dbus_bus.emitted[-1][4].unpack() == (nid, 3)


def test_abrir_no_leida_invoca_accion_antes_del_cierre():
    m = _manager_headless()
    nid = m.notify(app_name="t", app_icon="", summary="s", body="b",
                   actions=["default", "Abrir"],
                   hints={"transient": True}, expire_timeout=5000)
    m.take_unread()
    m.resolve_unread(nid, activate=True)
    nombres = [s[3] for s in m._dbus_bus.emitted]
    assert nombres[-2:] == ["ActionInvoked", "NotificationClosed"]
    assert m._dbus_bus.emitted[-2][4].unpack() == (nid, "default")


def test_resume_pump_reactiva_el_drenado():
    m = _manager_headless()
    _notify(m, 0)
    m.take_unread()
    m.resume_pump()
    assert m._paused is False


# ── centro: vista de no leídas ───────────────────────────────────────────

def test_el_centro_muestra_las_no_leidas(monkeypatch):
    monkeypatch.setattr(nc, "_records_recientes", lambda limit: [])
    fake = _FakeManager([_rec(1), _rec(2)])
    win = nc.CenterWindow(manager=fake)
    win.show()
    assert fake.taken == 1
    assert win._filter == "unread"
    assert win._lista.get_row_at_index(0).record["id"] == 1
    assert win._conteo.get_text() == "2 notificaciones"


def test_el_centro_ordena_no_leidas_antes_que_el_historial(monkeypatch):
    historial = [{"id": 99, "timestamp": 1_700_000_000,
                  "app_name": "Vieja", "summary": "Archivada", "body": ""}]
    monkeypatch.setattr(nc, "_records_recientes", lambda limit: historial)
    fake = _FakeManager([_rec(1)])
    win = nc.CenterWindow(manager=fake)
    win._set_filter("all")
    assert win._lista.get_row_at_index(0).record["id"] == 1
    assert win._lista.get_row_at_index(1).record["id"] == 99


def test_modos_compacto_comodo_y_detalle(monkeypatch):
    monkeypatch.setattr(nc, "_records_recientes", lambda limit: [])
    fake = _FakeManager([_rec(1), _rec(2)])
    win = nc.CenterWindow(manager=fake)
    win._set_modo("compact")
    assert win._modo == "compact" and win._lista is not None
    win._set_modo("comfort")
    assert win._modo == "comfort" and win._lista is not None
    win._set_modo("detail")
    assert win._modo == "detail" and win._paned is not None
    assert win._lista.get_row_at_index(0).record["id"] == 1


def test_descartar_delega_en_el_manager_y_refresca(monkeypatch):
    monkeypatch.setattr(nc, "_records_recientes", lambda limit: [])
    fake = _FakeManager([_rec(7)])
    win = nc.CenterWindow(manager=fake)
    win._descartar(_rec(7))
    assert fake.resolved == [(7, "user", False)]
    assert win._lista is None          # quedó el estado vacío


def test_cerrar_el_centro_reanuda_el_pump(monkeypatch):
    monkeypatch.setattr(nc, "_records_recientes", lambda limit: [])
    fake = _FakeManager([_rec(1)])
    win = nc.CenterWindow(manager=fake)
    win.show()
    win._on_close()
    assert fake.paused is False


def test_menu_de_bandeja_muestra_el_conteo_sin_leer():
    labels = [i["label"] for i in nc.menu_items(unread=4)]
    assert labels[0] == "Abrir historial (4 sin leer)"
    assert labels[1] == "Limpiar historial"
    assert [i["label"] for i in nc.menu_items()][0] == "Abrir historial"


def test_tray_toma_el_conteo_del_callback():
    import systray
    tray = systray.TrayIcon(unread_count=lambda: 3)
    assert tray._items()[0]["label"].endswith("(3 sin leer)")
    assert tray._items()[0]["id"] == 1


# ── toast: atajo al centro ──────────────────────────────────────────────

def test_el_atajo_solo_existe_con_cola_y_app_identificable():
    import toast_window as tw

    def card(pending, app="Brave"):
        return tw.ToastCard(app, "", "Título", "Cuerpo", None, None,
                            tw.DEFAULT_ACCENT, persistent=True,
                            pending_count=pending, on_open_center=lambda: None)

    assert card(0)._panel_visible() is False
    w = card(2)
    assert w._panel_visible() is True
    w._app_name = ""
    assert w._panel_visible() is False


def test_el_blanco_del_atajo_es_toda_la_fila_de_app():
    """El pill visual es chico; el click debe aceptarse en toda la fila."""
    import toast_window as tw
    from gi.repository import Gtk

    w = tw.ToastCard("Brave", "", "Título", "Cuerpo", None, None,
                     tw.DEFAULT_ACCENT, persistent=True, pending_count=1,
                     on_open_center=lambda: None)
    fr = w._frame(360, 240)
    w._snapshot_panel(Gtk.Snapshot.new(), fr)

    x0, y0, x1, y1 = w._panel_rect
    assert (x0, x1) == (fr.text_col_x, fr.text_col_x + fr.text_col_w)
    assert y1 - y0 == tw._APP_ROW_H
    assert w._in_panel_rect(x0 + 2, y0 + 2) is True
