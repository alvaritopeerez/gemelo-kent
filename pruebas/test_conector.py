"""Pruebas del conector EA que no necesitan red ni broker."""
import pytest

pytest.importorskip("requests")
pytest.importorskip("paho.mqtt")


def test_tras_reiniciar_conserva_el_ultimo_valor():
    # Si la EA va con retraso justo al arrancar, la señal se marca obsoleta con su último
    # valor (1,35 m), no sin valor («— m»), como pasó el 06/12 a las 22:47.
    from conectores.conector_ea import mensajes_previos
    datos = {"ultimo_ts": {"KENT_VB.level": "2026-12-06T21:35:14Z", "PLU_585022.rainfall": "2026-11-01T00:00:00Z"},
             "ultimo_valor": {"KENT_VB.level": 1.351, "PLU_585022.rainfall": None}}
    previos = mensajes_previos(datos)
    assert previos["KENT_VB.level"]["body"]["v"] == 1.351
    assert previos["KENT_VB.level"]["body"]["k"] == 0
    assert "PLU_585022.rainfall" not in previos   # sin valor guardado, nada que conservar
    assert mensajes_previos({}) == {}
