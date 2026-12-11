"""Si plasmashell reclama `org.freedesktop.Notifications`, el daemon no puede
quedar idle para siempre en silencio: tiene que avisar y reintentar solo.

Antes de este fix, `_on_name_lost` sólo apagaba un flag que nadie leía: el
daemon quedaba vivo, con bandeja, y sin recibir una sola notificación hasta
un restart manual. Spec `contrato-dbus`.
"""
from unittest.mock import Mock

import daemon

NOMBRE = "org.freedesktop.Notifications"


def _daemon_sin_gtk():
    """Instancia sin `__init__`: no abre manager, bandeja ni ventana."""
    d = daemon.NotificationDaemon.__new__(daemon.NotificationDaemon)
    d._owned = True
    d._retry_pending = False
    d._aviso_perdida = False
    d._bus = Mock()
    return d


def test_perder_el_nombre_avisa_y_programa_un_solo_reintento(monkeypatch, capsys):
    d = _daemon_sin_gtk()
    programados = []
    monkeypatch.setattr(daemon.GLib, "timeout_add_seconds",
                        lambda s, cb: programados.append((s, cb)) or len(programados))

    d._on_name_lost(None, NOMBRE)

    assert d._owned is False
    assert len(programados) == 1
    assert programados[0][0] == daemon.REINTENTO_BUS_S
    assert NOMBRE in capsys.readouterr().err

    # Otro aviso del bus mientras el reintento sigue armado: no duplica timer.
    d._on_name_lost(None, NOMBRE)
    assert len(programados) == 1
    assert capsys.readouterr().err == ""      # el aviso se emite una sola vez


def test_el_reintento_reclama_el_nombre_sobre_la_conexion_viva(monkeypatch):
    d = _daemon_sin_gtk()
    d._owned = False
    d._retry_pending = True
    llamadas = []
    monkeypatch.setattr(daemon.Gio, "bus_own_name_on_connection",
                        lambda *a: llamadas.append(a))

    assert d._reintentar_nombre() is False     # no repite el timer
    assert d._retry_pending is False
    assert llamadas[0][0] is d._bus
    assert llamadas[0][1] == NOMBRE


def test_no_reintenta_si_ya_es_dueno_y_el_arranque_no_loguea(monkeypatch, capsys):
    d = _daemon_sin_gtk()
    llamadas = []
    monkeypatch.setattr(daemon.Gio, "bus_own_name_on_connection",
                        lambda *a: llamadas.append(a))

    d._reintentar_nombre()
    assert llamadas == []                      # sigue siendo dueño: nada que hacer

    d._on_name_lost(None, NOMBRE)
    d._on_name_acquired(None, NOMBRE)
    assert "recuper" in capsys.readouterr().err

    # Arranque normal (nunca hubo pérdida): no ensucia el journal.
    d._on_name_acquired(None, NOMBRE)
    assert capsys.readouterr().err == ""
