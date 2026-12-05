"""Pruebas de la asignación de Q y K (REQ-0012 a REQ-0015)."""
from comun import vqk
from comun.catalogo import catalogo

VB = catalogo()["KENT_VB.level"]
LLUVIA = catalogo()["PLU_584772.rainfall"]


def test_valor_normal_es_correcto():
    assert vqk.coherencia(1.3, VB, vqk.EstadoTag()) == vqk.K_OK


def test_valor_ausente():
    assert vqk.coherencia(None, VB, vqk.EstadoTag()) == vqk.K_AUSENTE


def test_fuera_de_rango_con_margen_del_10():
    e = vqk.EstadoTag()
    assert vqk.coherencia(3.86 * 1.09, VB, e) == vqk.K_OK          # dentro del margen
    assert vqk.coherencia(3.86 * 1.11, VB, vqk.EstadoTag()) == vqk.K_RANGO_SUP
    assert vqk.coherencia(0.5, VB, vqk.EstadoTag()) == vqk.K_RANGO_INF


def test_salto_no_fisico():
    e = vqk.EstadoTag()
    vqk.coherencia(1.30, VB, e)
    assert vqk.coherencia(2.10, VB, e) == vqk.K_SALTO
    assert vqk.coherencia(2.15, VB, e) == vqk.K_OK  # el siguiente se evalúa contra el último


def test_congelado_tras_seis_horas():
    e = vqk.EstadoTag()
    ks = [vqk.coherencia(1.300, VB, e) for _ in range(vqk.N_CONGELADO + 1)]
    assert ks[-2] == vqk.K_OK and ks[-1] == vqk.K_CONGELADO


def test_lluvia_cero_repetida_no_es_congelado():
    e = vqk.EstadoTag()
    assert all(vqk.coherencia(0.0, LLUVIA, e) == vqk.K_OK for _ in range(100))


def test_calidad_por_antiguedad_y_por_fallo():
    assert vqk.calidad(600, 900, False) == vqk.Q_OK
    assert vqk.calidad(4 * 900 + 1, 900, False) == vqk.Q_FALLO
    assert vqk.calidad(10, 900, True) == vqk.Q_FALLO


def test_utilizable():
    assert vqk.es_utilizable(0, 0) and vqk.es_utilizable(0, 30)
    assert not vqk.es_utilizable(1, 0) and not vqk.es_utilizable(0, 50)
