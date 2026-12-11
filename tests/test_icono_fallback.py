"""Fallback de iconos: sin image-path, icono libre; Verdantis = isotipo."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gtk

import notification_center as nc
import toast_helpers as th
from test_centro_no_leidas import _FakeManager, _rec


def _pb():
    return GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 4, 4)


def test_reconoce_solo_las_notificaciones_propias():
    assert th._es_app_propia("Verdantis")
    assert th._es_app_propia("verdantis")
    assert th._es_app_propia("", "verdantis.desktop")
    assert not th._es_app_propia("Brave")
    assert not th._es_app_propia("", "brave-browser.desktop")


def test_verdantis_usa_el_isotipo_oficial(monkeypatch):
    propio, generico = _pb(), _pb()
    monkeypatch.setattr(th, "_official_icon", lambda size: propio)
    monkeypatch.setattr(th, "_icon_from_theme", lambda nombre, size: generico)
    assert th._fallback_app_icon("Verdantis", 16) is propio


def test_app_ajena_usa_un_icono_libre_del_tema(monkeypatch):
    generico = _pb()
    monkeypatch.setattr(th, "_icon_from_theme", lambda nombre, size: generico)
    assert th._fallback_app_icon("Brave", 16) is generico


def test_sin_tema_queda_la_inicial(monkeypatch):
    inicial = _pb()
    monkeypatch.setattr(th, "_icon_from_theme", lambda nombre, size: None)
    monkeypatch.setattr(th, "_make_placeholder_icon", lambda nombre, size: inicial)
    assert th._fallback_app_icon("Brave", 16) is inicial


def test_nombre_de_tema_inexistente_no_devuelve_image_missing():
    """lookup_icon cae en image-missing; aceptarlo tapaba la campana/isotipo."""
    assert th._icon_from_theme("definitely-not-an-icon-xyz", 16) is None


def test_imagen_izquierda_ajena_usa_la_inicial(monkeypatch):
    """La campana genérica es para la fila de app; la imagen de 80 px no."""
    generico, inicial = _pb(), _pb()
    monkeypatch.setattr(th, "_icon_from_theme", lambda nombre, size: generico)
    monkeypatch.setattr(th, "_make_placeholder_icon", lambda nombre, size: inicial)
    assert th._app_image_fallback("Brave", 80) is inicial


def test_imagen_izquierda_propia_usa_el_isotipo(monkeypatch):
    propio, inicial = _pb(), _pb()
    monkeypatch.setattr(th, "_official_icon", lambda size: propio)
    monkeypatch.setattr(th, "_make_placeholder_icon", lambda nombre, size: inicial)
    assert th._app_image_fallback("Verdantis", 80) is propio


def test_el_centro_muestra_imagen_no_la_inicial(monkeypatch):
    monkeypatch.setattr(nc, "_records_recientes", lambda limit: [])
    fake = _FakeManager([_rec(1, app_name="Verdantis")])
    win = nc.CenterWindow(manager=fake)
    avatar = win._avatar(_rec(1, app_name="Verdantis"), 38)
    assert isinstance(avatar, Gtk.Image)
    assert avatar.get_pixel_size() == 38


def test_el_centro_usa_el_placeholder_para_una_app_ajena(monkeypatch):
    """La lista no repite la campana genérica: usa la inicial de la app."""
    monkeypatch.setattr(nc, "_records_recientes", lambda limit: [])
    sentinel = _pb()
    monkeypatch.setattr(th, "_get_app_icon_from_desktop",
                        lambda *a, **k: None)
    monkeypatch.setattr(th, "_icon_from_theme", lambda *a, **k: None)
    monkeypatch.setattr(th, "_app_image_fallback", lambda *a, **k: sentinel)
    fake = _FakeManager([_rec(1, app_name="Brave")])
    win = nc.CenterWindow(manager=fake)

    win._avatar(_rec(1, app_name="Brave"), 38)

    assert win._icon_cache["Brave"] is sentinel
