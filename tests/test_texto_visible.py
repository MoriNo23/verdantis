"""El título del navegador ya no se pliega en la línea de app.

La app muestra sólo el nombre ("Brave") y el summary va en su fila de título,
con el body debajo: título + body juntos es la lectura correcta. La card vacía
sigue cayendo al texto neutro.
"""
import replay
import toast_window as tw
from test_contrato_dbus import _manager_headless


def test_daemon_navegador_no_pliega_titulo():
    m = _manager_headless()
    vistos = []
    m._show_popup = lambda nid, kw: vistos.append(kw)
    m.notify(app_name="Brave", summary="Mi pestaña", body="Mensaje nuevo",
             hints={"transient": True, "desktop-entry": "brave-browser"},
             expire_timeout=5000)
    kw = vistos[0] if vistos else m._pending[0][1]
    assert kw.get("hide_title", False) is False
    assert kw.get("app_label") is None
    assert kw["titulo"] == "Mi pestaña"


def test_daemon_navegador_sin_body_tampoco_pliega():
    m = _manager_headless()
    vistos = []
    m._show_popup = lambda nid, kw: vistos.append(kw)
    m.notify(app_name="Brave", summary="Mi pestaña", body="",
             hints={"transient": True, "desktop-entry": "brave-browser"},
             expire_timeout=5000)
    kw = vistos[0] if vistos else m._pending[0][1]
    assert kw.get("hide_title", False) is False
    assert kw["app_name"] == "Brave"
    assert kw["titulo"] == "Mi pestaña"


def test_replay_navegador_no_pliega_titulo():
    rec = {"app_name": "Brave", "summary": "Mi pestaña", "body": "",
           "hints": {"desktop-entry": "brave-browser"}, "duration": 6000}
    kw = replay.record_a_kwargs(rec)
    assert kw.get("hide_title", False) is False
    assert kw.get("app_label") is None
    assert kw["titulo"] == "Mi pestaña"


def test_card_vacia_recibe_texto_neutro():
    w = tw.ToastCard("sim", "", "", "", None, None, tw.DEFAULT_ACCENT,
                     persistent=True)
    assert w._titulo == "Notificación"
