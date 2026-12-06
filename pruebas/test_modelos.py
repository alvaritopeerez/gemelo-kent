"""Pruebas de los modelos con datos SINTÉTICOS (no sustituyen a la validación
con datos reales, que está en modelos/resultados)."""
import math

import numpy as np
import pytest

from modelos import nucleo as N
from modelos.diagnostico import diagnosticar
from pruebas.sintetico import generar


def _df():
    s = generar(dias=28)
    df = s[["VB", "BOW", "SPR", "MNT"]].copy()
    df["P"] = s[["P1", "P2", "P3"]].mean(axis=1)
    return df


def test_arx_mejora_a_la_persistencia_en_validacion():
    df = _df()
    corte = int(len(df) * 0.7)
    m = N.ajustar_arx(df.iloc[:corte], 8, N.AGUAS_ARRIBA)
    met = N.evaluar_arx(m, df.iloc[corte:])
    assert met["habilidad_vs_persistencia"] > 0.5
    assert met["rmse_m"] < 0.05


def test_arx_serializa_y_recupera():
    df = _df()
    m = N.ajustar_arx(df, 4, [])
    m2 = N.ARX.de_dict(m.a_dict())
    X = N.matriz_arx(df, []).dropna().iloc[[-1]]
    assert np.allclose(m.predecir(X), m2.predecir(X))


def test_sindy_es_disperso_y_simula():
    df = _df()
    p = N.ajustar_sindy(df["MNT"], df["P"], umbral=0.05)
    assert sum(1 for c in p["coeficientes"] if c != 0) <= 5
    sim = N.simular_sindy_serie(p, df["MNT"], df["P"])
    assert N.metricas(df["MNT"].to_numpy(), sim.to_numpy())["nse"] > 0.5


def test_probabilidad_y_tiempo_hasta_umbral():
    assert math.isclose(N.prob_superar(2.0, 0.05, 2.0), 0.5)
    assert N.prob_superar(1.5, 0.05, 2.0) < 0.001
    assert N.minutos_hasta(1.8, 1.9, 2.1, 2.0) == 90
    assert N.minutos_hasta(1.5, 1.6, 1.7, 2.0) is None


def test_decision_escalonada():
    assert N.decidir(1.3, 0.0, 1.3, 1.3, 0.02, 0.04, 0.0, "completo")["estado"] == 0
    assert N.decidir(1.7, 0.08, 1.8, 1.9, 0.02, 0.04, 0.0, "completo")["estado"] == 1
    d = N.decidir(1.85, 0.10, 1.97, 2.10, 0.02, 0.04, 5.0, "completo")
    assert d["estado"] == 2 and d["minutos_hasta_umbral"] is not None
    assert N.decidir(2.7, 0.10, 2.8, 2.9, 0.02, 0.04, None, "reducido")["estado"] == 3
    assert any("Sin previsión" in f for f in N.decidir(2.7, 0.1, 2.8, 2.9, 0.02, 0.04, None, "reducido")["fundamentos"])


def test_diagnostico_modos_de_fallo():
    ult = {"KENT_VB.level": {"q": 0, "k": 0, "ts": "x", "elemento": "SEN-730506-NIV"},
           "KENT_BOW.level": {"q": 1, "k": 0, "ts": "x", "elemento": "SEN-730120-NIV", "motivo": "comunicacion"},
           "MINT_MB.level": {"q": 0, "k": 20, "v": 0.5, "ts": "x", "elemento": "SEN-730404-NIV"},
           "SPRINT_SM.level": {"q": 0, "k": 50, "v": 3.0, "ts": "x", "elemento": "SEN-730203-NIV"},
           "PLU_585022.rainfall": {"q": 1, "k": 1, "ts": "x", "elemento": "PLU-585022"}}
    h = diagnosticar({"ultimos": ult,
                      "cambio_1h": {"KENT_VB.level": 0.3, "KENT_BOW.level": 0.0, "SPRINT_SM.level": 0.01, "MINT_MB.level": 0.0},
                      "lluvia_3h": {"PLU_584772.rainfall": 0.0, "PLU_585512.rainfall": 0.2, "PLU_585022.rainfall": 12.0},
                      "residuos_1h": [-0.2, -0.25, -0.3], "sigma_1h": 0.02})
    codigos = {x["codigo"] for x in h}
    assert {"FM-01", "FM-02", "FM-03", "FM-04", "FM-06"} <= codigos
    # FM-01 de un pluviómetro: no cambia la variante de MOD-002, solo la lluvia media
    plu = next(x for x in h if x["codigo"] == "FM-01" and x["tags"] == ["PLU_585022.rainfall"])
    assert "lluvia media" in plu["efecto"] and "variante" not in plu["accion"] and "no publica" in plu["evidencia"]
    bow = next(x for x in h if x["codigo"] == "FM-01" and x["tags"] == ["KENT_BOW.level"])
    assert "variante reducida" in bow["accion"] and "no responde" in bow["evidencia"]
    # FM-05 exige además que no llueva en la cuenca
    h2 = diagnosticar({"ultimos": {}, "cambio_1h": {"KENT_VB.level": 0.3, "KENT_BOW.level": 0.0,
                                                    "SPRINT_SM.level": 0.01, "MINT_MB.level": 0.0},
                       "lluvia_3h": {"PLU_584772.rainfall": 0.0, "PLU_585512.rainfall": 0.2, "PLU_585022.rainfall": 0.0}})
    assert [x["codigo"] for x in h2] == ["FM-05"]


def test_subir_es_inmediato_y_bajar_se_confirma():
    """Histéresis temporal del estado (sesión 12): el aviso no parpadea."""
    assert N.confirmar_bajada(None, 2, 0) == (2, 0)
    assert N.confirmar_bajada(1, 2, 0) == (2, 0)          # subir: inmediato
    estado, racha = 2, 0
    for propuesto in (1, 1, 1):                           # tres lecturas pidiendo bajar
        estado, racha = N.confirmar_bajada(estado, propuesto, racha)
        assert estado == 2
    estado, racha = N.confirmar_bajada(estado, 2, racha)  # vuelve a subir: se corta la racha
    assert (estado, racha) == (2, 0)
    for _ in range(N.CICLOS_CONFIRMAR_BAJADA):
        estado, racha = N.confirmar_bajada(estado, 0, racha)
    assert (estado, racha) == (0, 0)
    d = N.decidir(1.3, 0.0, 1.3, 1.3, 0.02, 0.04, 0.0, "completo", estado_minimo=2)
    assert d["estado"] == 2 and d["estado_texto"] == "AVISO"


def test_api_de_modelos_documentada_y_ejecutable():
    """La página /docs necesita /openapi.json; y las entradas de MOD-002 y
    MOD-001 tienen que llegar como cuerpo JSON, no como parámetros sueltos."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from modelos.servicio import Motor, crear_api

    c = TestClient(crear_api(Motor()))
    assert c.get("/openapi.json").status_code == 200
    r = c.post("/modelos/MOD-002/ejecutar", json={"VB": [1.3] * 25, "BOW": [0.4] * 25, "SPR": [0.3] * 25,
                                                  "MNT": [0.3] * 25, "P": [0.0] * 25})
    assert r.status_code == 200 and abs(r.json()["pred_1h_m"] - 1.3) < 0.2
    r = c.post("/modelos/MOD-001/simular", json={"h0": 0.3, "lluvia_mm_15min": [2.0] * 8 + [0.0] * 16})
    assert r.status_code == 200 and len(r.json()["nivel_m"]) > 0
