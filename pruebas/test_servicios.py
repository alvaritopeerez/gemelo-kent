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


def test_aceptar_abre_plan_de_actuacion_y_la_maqueta_ve_las_barreras(cliente):
    c, m = cliente
    guardia = cab("guardia", "guardia-kent")
    m.E.recomendacion = {"id": "r-aviso", "estado": 2, "estado_texto": "AVISO", "v": "Preparar..."}
    assert c.post("/api/actuacion/tareas/vecinos", headers=guardia).status_code == 409  # aún no hay plan
    r = c.post("/api/recomendacion/r-aviso/respuesta", json={"decision": "aceptada"}, headers=guardia).json()["datos"]
    plan = r["actuacion"]
    assert plan["estado"] == "AVISO" and {t["id"] for t in plan["tareas"]} == {"equipo", "barreras_prep", "vecinos"}
    assert c.post("/api/actuacion/tareas/barreras_prep", headers=cab("consulta", "consulta-kent")).status_code == 403
    assert c.post("/api/actuacion/tareas/barreras_prep", headers=guardia).status_code == 200
    maq = c.get("/api/maqueta", headers=guardia).json()["datos"]
    assert maq["barreras"] == "preparadas"
    assert maq["plan"]["hechas"] == ["barreras_prep"] and "vecinos" in [t["id"] for t in maq["plan"]["tareas"]]
    # Sube a ALERTA: lo hecho se conserva y aparecen las tareas nuevas
    m.E.recomendacion = {"id": "r-alerta", "estado": 3, "estado_texto": "ALERTA"}
    c.post("/api/recomendacion/r-alerta/respuesta", json={"decision": "aceptada"}, headers=guardia)
    ids = {t["id"]: t for t in m.E.actuacion["tareas"]}
    assert ids["barreras_prep"]["hecha"] and not ids["barreras"]["hecha"]
    c.post("/api/actuacion/tareas/barreras", headers=guardia)
    assert c.get("/api/maqueta", headers=guardia).json()["datos"]["barreras"] == "montadas"
    # Vuelve a NORMAL: solo queda retirar, y al hacerlo se cierra
    m.E.recomendacion = {"id": "r-normal", "estado": 0, "estado_texto": "NORMAL"}
    c.post("/api/recomendacion/r-normal/respuesta", json={"decision": "aceptada"}, headers=guardia)
    assert [t["id"] for t in m.E.actuacion["tareas"] if not t["hecha"]] == ["retirar"]
    c.post("/api/actuacion/tareas/retirar", headers=guardia)
    maq = c.get("/api/maqueta", headers=guardia).json()["datos"]
    assert m.E.actuacion["cerrada"] and maq["barreras"] is None and maq["plan"] is None
    eventos = [l for l in (m.REGISTROS / "auditoria.jsonl").read_text(encoding="utf-8").splitlines() if "actuacion" in l or "tarea" in l]
    assert len(eventos) >= 6


def test_rechazar_no_abre_plan(cliente):
    c, m = cliente
    m.E.recomendacion = {"id": "r1", "estado": 2, "estado_texto": "AVISO"}
    c.post("/api/recomendacion/r1/respuesta", json={"decision": "rechazada", "comentario": "falsa alarma"},
           headers=cab("guardia", "guardia-kent"))
    assert m.E.actuacion is None


def test_la_web_no_se_queda_en_cache(cliente):
    c, _ = cliente
    r = c.get("/web/app.js")
    assert r.status_code == 200 and r.headers.get("cache-control") == "no-cache"
