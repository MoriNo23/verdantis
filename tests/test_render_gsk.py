"""Tests del pipeline de render GSK (el gap que dejó pasar el bug de contraste).

Hasta v0.15.2 no había NINGÚN test que ejecutara `do_snapshot`: los 91 tests
eran de lógica y el render solo se verificaba a ojo. Estos tests construyen un
`Gtk.Snapshot` real sin ventana (headless), ejecutan el snapshot del widget y
serializan el `Gsk.RenderNode` resultante para comprobar que los nodos de la
vibrancia (gradiente, sombra, clip redondeado, texto, botones) están presentes.

Si un cambio rompe el pipeline de dibujo, la serialización cambia y el test
falla — sin depender del ojo ni de KWin.
"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
from gi.repository import Gtk

import toast_window as wp


def _widget(cuerpo="Tu código de verificación es 482193",
            acciones=None, ancho=360, alto=200, urgencia=1,
            acento="#80cbc4"):
    """Widget mínimo con los atributos que do_snapshot consulta."""
    w = wp.ToastCard.__new__(wp.ToastCard)
    title_fs, body_fs, app_fs = wp._font_sizes(
        "Título", wp._TEXT_COL_W - wp._CLOSE_RAIL_W, 1.0, False)
    w.__dict__.update(
        _cuerpo=cuerpo, _app_name="Brave", _hide_title=False, _expanded=False,
        _title_fs=title_fs, _body_fs=body_fs, _app_fs=app_fs,
        _actions=acciones or [], _fraction=0.6, _hover=False,
        _accent_rgb=wp._hex_rgb(acento), _urgency=urgencia,
        _card_bg=wp._hex_rgb(wp._CARD_BG_HEX),
        _left_title=wp._hex_rgb(wp._TXT_TITLE_L),
        _left_body=wp._hex_rgb(wp._TXT_BODY_L),
        _left_app=wp._hex_rgb(wp._TXT_APP_L),
        _right_title=wp._hex_rgb(wp._TXT_TITLE_R),
        _right_body=wp._hex_rgb(wp._TXT_BODY_R),
        _right_app=wp._hex_rgb(wp._TXT_APP_R),
        _titulo="Título", _app_label=None, _font_scale=1.0,
        _image_left_pb=None, _image_pb=None, _app_icon_pb=None,
        _action_icon_pbs={}, _action_rects=[], _close_rect=None,
        _copy_rect=None,
        _copy_text=wp._find_code(cuerpo), _copy_done=False,
        _pressed_copy=False, _hover_copy=False, _hover_close=False,
        _pressed_action_idx=None, _pressed_close=False, _hover_action_idx=None,
        _pending_count=0, _on_open_center=None, _panel_rect=None,
        _hover_panel=False, _pressed_panel=False,
    )
    w.get_width = lambda: ancho
    w.get_height = lambda: alto
    w.queue_draw = lambda: None
    return w


def _nodos(cuerpo, acciones=None, urgencia=1, acento="#80cbc4"):
    """Serializa el render node del widget y devuelve el texto de los nodos."""
    w = _widget(cuerpo, acciones, urgencia=urgencia, acento=acento)
    snap = Gtk.Snapshot.new()
    w.do_snapshot(snap)
    node = snap.to_node()
    assert node is not None, "do_snapshot no produjo ningún nodo"
    return node.serialize().get_data().decode("latin1", "replace"), w


def test_render_gsk_clude_gradiente_sombra_y_clip_redondeado():
    """La vibrancia no es plano: gradiente + sombra + esquinas redondeadas."""
    data, _ = _nodos("Hola mundo")
    for nodo in ("linear-gradient", "outset-shadow", "rounded-clip"):
        assert nodo in data, "falta el nodo GSK %r en el render" % nodo


def test_render_gsk_dibuja_texto():
    """El body y el título se rasterizan con nodos de texto (append_layout)."""
    data, _ = _nodos("Hola mundo")
    assert "text" in data, "el render no contiene nodos de texto"


def test_render_gsk_botones_publican_rect_y_se_dibujan():
    """La fila de acciones publica rects y se dibuja (2 botones caben)."""
    data, w = _nodos("Mensaje", [("a", "Marcar como leída"), ("b", "Responder")])
    assert len(w._action_rects) == 2
    # Con 2 acciones D-Bus la fila ya ocupa todo el ancho: el botón Copiar
    # local no tiene hueco y no se dibuja (comportamiento correcto, sin solape).
    for nodo in ("rounded-clip", "text"):
        assert nodo in data


def test_render_gsk_copiar_solo_sin_acciones_db():
    """El botón Copiar local aparece cuando no hay acciones D-Bus compitiendo."""
    data, w = _nodos("Tu código de verificación es 482193")
    assert w._action_rects == []
    assert w._copy_rect is not None, "sin acciones D-Bus debe aparecer Copiar"


def test_render_gsk_sin_codigo_no_dibuja_banda_copiar():
    """Sin código de verificación no hay banda: la mayoría de los toasts no
    tiene código (26 de 1000 en el historial) y una banda de 36 px en todos
    era peso visual sin uso."""
    data, w = _nodos("Reunión a las 5pm")
    assert w._copy_text is None
    assert w._copy_rect is None


def test_render_gsk_codigo_muestra_boton_copiar():
    """Con código de verificación, el botón Copiar código se dibuja."""
    data, w = _nodos("Tu código de verificación es 482193")
    assert w._copy_text == "482193"
    assert w._copy_rect is not None
    assert "text" in data


def test_render_gsk_wipe_recorta_con_clip():
    """El frente de tiempo (fraction<1) genera nodos de recorte."""
    data, _ = _nodos("Hola mundo")
    assert "clip" in data, "el wipe no recorta la parte ya transcurrida"


def test_render_gsk_sin_ventana_no_lanza():
    """Regresión: el snapshot debe funcionar headless (sin GdkWindow)."""
    w = _widget("Hola")
    snap = Gtk.Snapshot.new()
    w.do_snapshot(snap)          # no debe lanzar
    assert snap.to_node() is not None


def test_alto_del_card_reserva_la_fila_de_copiar():
    """REGRESIÓN (v0.15.5): la fila del botón Copiar se dibujaba fuera del card
    (alto 112 vs copy_rect y=134) y quedaba recortada: invisible en el desktop.
    `desired_height` debe reservar la banda de acciones también para Copiar."""
    w = _widget("Tu código de verificación es 482193")
    snap = Gtk.Snapshot.new()
    w.do_snapshot(snap)
    assert w._copy_rect is not None
    assert w.desired_height() >= w._copy_rect[3], (
        "el botón Copiar queda fuera del card (alto %s < %s)"
        % (w.desired_height(), w._copy_rect[3]))


def test_render_gsk_atajo_no_leidas_visible_y_abre_el_centro():
    """Con cola pendiente, el toast pinta el pill y el click abre el centro y
    cierra este toast (si no, el layer-shell taparía la ventana del centro)."""
    abiertos, cerrados = [], []
    w = _widget("Mensaje")
    w._pending_count = 3
    w._on_open_center = lambda: abiertos.append(True)
    w._on_close = lambda source: cerrados.append(source)
    snap = Gtk.Snapshot.new()
    w.do_snapshot(snap)
    assert w._panel_rect is not None, "con pendientes debe publicarse el rect"
    x0, y0, x1, y1 = w._panel_rect
    x, y = (x0 + x1) / 2, (y0 + y1) / 2
    w._on_press_xy(x, y)
    assert w._pressed_panel is True
    w._on_release_xy(x, y)
    assert abiertos == [True]
    assert cerrados == ["user"]


def test_render_gsk_atajo_no_leidas_oculto_sin_cola():
    w = _widget("Mensaje")
    w._on_open_center = lambda: None
    w.do_snapshot(Gtk.Snapshot.new())
    assert w._panel_rect is None
