"""Escala tipográfica del toast: jerarquía real, sin cards que exploten.

Antes de v0.15.11 título y body compartían 11 px y la app bajaba a 10: la
jerarquía dependía solo del peso. Ahora la escala es title > body > app y estos
tests la fijan, además de acotar el alto del card para que un body largo no
empuje el contenido fuera de la superficie.
"""
import toast_window as wp


def test_jerarquia_de_tamanos():
    assert wp._TITLE_FS > wp._BODY_FS >= wp._APP_FS


def test_minimos_legibles():
    assert wp._TITLE_FS >= 13
    assert wp._BODY_FS >= 10
    assert wp._APP_FS >= 10


def test_escala_por_resolucion_conserva_la_jerarquia():
    """El `font_scale` de monitores chicos no puede aplanar la escala."""
    for fs in (0.85, 0.92, 1.0, 1.15):
        title = max(9, round(wp._TITLE_FS * fs))
        body = max(9, round(wp._BODY_FS * fs))
        app = max(8, round(wp._APP_FS * fs))
        assert title >= body >= app


def test_body_largo_no_explota_el_card():
    """3 líneas visibles: el alto queda acotado (la card mide 360 de ancho)."""
    largo = "palabra " * 120
    alto = wp.ToastWindow.calc_card_height(
        "Brave", largo, "", text_width=212, actions_count=0, has_copy=True)
    assert alto <= 220, "card de %s px: ¿se perdió el cap de 3 líneas?" % alto


def test_titulo_corto_conserva_la_escala_base():
    assert wp._font_sizes("Corto", 212, 1.0) == (13, 10, 10)


def test_titulo_largo_encoge_titulo_y_body_proporcionalmente():
    largo = ("Un título de notificación extremadamente largo "
             "que no entra en la columna de texto")
    t_base, b_base, a_base = wp._font_sizes("Corto", 212, 1.0)
    t_largo, b_largo, a_largo = wp._font_sizes(largo, 212, 1.0)
    assert t_largo < t_base, "el título largo tiene que bajar de tamaño"
    assert b_largo < b_base, "el body acompaña la reducción del título"
    assert a_largo <= a_base
    assert t_largo >= b_largo >= a_largo >= 8


def test_card_usa_los_tamanos_encogidos_en_el_frame():
    largo = ("Un título de notificación extremadamente largo "
             "que no entra en la columna de texto")
    w = wp.ToastCard("Brave", None, largo, "Cuerpo de prueba",
                     None, None, wp.DEFAULT_ACCENT, persistent=True)
    fr = w._frame(360, 240)
    esperado = wp._font_sizes(largo, 212, w._font_scale)
    assert (fr.title_fs, fr.body_fs, fr.app_fs) == esperado
