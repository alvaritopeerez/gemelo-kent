"""Pruebas de la API de servicios (roles, alertas, envoltura). Se ejecutan
dentro del contenedor, donde está FastAPI; fuera se saltan."""
import base64
import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("REGISTROS", str(tmp_path))
    monkeypatch.setenv("TOKEN_INTERNO", "t-prueba")
    import importlib
    from fastapi.testclient import TestClient
    import servicios.app as app_mod
    importlib.reload(app_mod)
    return TestClient(app_mod.app), app_mod  # sin 'with': no arranca MQTT


def cab(u, p):
    return {"Authorization": "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()}


def test_sin_credenciales_401(cliente):
    c, _ = cliente
    assert c.get("/api/estado").status_code == 401


def test_rol_insuficiente_403(cliente):
    c, _ = cliente
    assert c.get("/api/salud", headers=cab("consulta", "consulta-kent")).status_code == 403
    assert c.get("/api/salud", headers=cab("admin", "admin-kent")).status_code == 200


def test_alertas_necesitan_token_y_se_filtran_por_rol(cliente):
    c, _ = cliente
    a = {"categoria": "sistema", "gravedad": "aviso", "titulo": "prueba sistema", "detalle": "", "origen": "test"}
    assert c.post("/api/alertas", json=a).status_code == 403
    assert c.post("/api/alertas", json=a, headers={"X-Token-Interno": "t-prueba"}).status_code == 200
    h = {**a, "categoria": "hidrologica", "titulo": "prueba hidro"}
    c.post("/api/alertas", json=h, headers={"X-Token-Interno": "t-prueba"})
    vistas_usuario = [x["titulo"] for x in c.get("/api/alertas", headers=cab("consulta", "consulta-kent")).json()["datos"]]
    vistas_admin = [x["titulo"] for x in c.get("/api/alertas", headers=cab("admin", "admin-kent")).json()["datos"]]
    assert "prueba hidro" in vistas_usuario and "prueba sistema" not in vistas_usuario
    assert "prueba sistema" in vistas_admin


def test_envoltura_homogenea(cliente):
    c, _ = cliente
    r = c.get("/api/maqueta", headers=cab("consulta", "consulta-kent")).json()
    assert set(r) == {"estado", "mensaje", "datos", "errores"}
    assert any(e["id"] == "EST-730506" for e in r["datos"]["elementos"])


def test_discrepancia_asbuilt_genera_alerta(cliente):
    _, m = cliente
    n = len(m.E.alertas)
    m.comparar_asbuilt({"estacion": "730506", "estado": "statusSuspended", "datum_m": 40.84,
                        "rango_tipico_m": [1.032, 2.0], "maximo_registro_m": 3.86})
    assert len(m.E.alertas) == n + 1 and m.E.alertas[-1]["categoria"] == "maqueta"


def test_sesion_por_formulario_y_cookie(cliente):
    c, _ = cliente
    assert c.post("/api/sesion", json={"usuario": "guardia", "clave": "mala"}).status_code == 401
    r = c.post("/api/sesion", json={"usuario": "guardia", "clave": "guardia-kent"})
    assert r.status_code == 200 and "sesion_kent" in r.cookies
    assert c.get("/api/yo").json()["datos"]["rol"] == "operador"
    assert c.get("/", follow_redirects=False).status_code == 200


def test_portada_sin_sesion_redirige(cliente):
    c, _ = cliente
    r = c.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/entrar"
