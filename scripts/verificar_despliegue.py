"""Comprobación de punta a punta de un despliegue recién levantado.

Solo usa la biblioteca estándar, así que corre en cualquier máquina con
Python 3, dentro o fuera de Docker. La usa el flujo de GitHub Actions
(.github/workflows/verificar.yml) para probar el gemelo en una máquina
distinta del portátil del autor, y se puede lanzar a mano:

  python scripts/verificar_despliegue.py produccion      # datos en vivo de la EA
  python scripts/verificar_despliegue.py ensayo          # crecida del 30/11 reproducida

Cada comprobación imprime OK o FALLO con su evidencia; al final, el número
de fallos es el código de salida.
"""

from __future__ import annotations

import base64
import json
import sys
import time
import urllib.error
import urllib.request

FALLOS = []


def pedir(url, metodo="GET", cuerpo=None, usuario=None, clave=None):
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    req = urllib.request.Request(url, data=datos, method=metodo, headers={"Content-Type": "application/json"})
    if usuario:
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{usuario}:{clave}".encode()).decode())
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            crudo = r.read()
            try:
                texto = crudo.decode()
            except UnicodeDecodeError:
                return r.status, crudo  # ficheros binarios, como la maqueta kent.bin
            return r.status, (json.loads(texto) if texto.startswith(("{", "[")) else texto)
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError):
        return 0, None


def comprobar(nombre, ok, evidencia=""):
    print(f"[{'OK' if ok else 'FALLO'}] {nombre}" + (f" · {evidencia}" if evidencia else ""), flush=True)
    if not ok:
        FALLOS.append(nombre)


def esperar(nombre, funcion, limite_s, cada_s=10):
    """Repite `funcion` hasta que devuelva algo verdadero o se acabe el tiempo."""
    t0 = time.time()
    while time.time() - t0 < limite_s:
        r = funcion()
        if r:
            comprobar(nombre, True, f"{r} (a los {time.time() - t0:.0f} s)")
            return r
        time.sleep(cada_s)
    comprobar(nombre, False, f"sin resultado en {limite_s} s")
    return None


def leer_env(fichero, clave, defecto=""):
    try:
        for linea in open(fichero, encoding="utf-8"):
            if linea.startswith(clave + "="):
                return linea.split("=", 1)[1].strip()
    except OSError:
        pass
    return defecto


def a_ms(t):
    """Grafana acepta 'now-2d' tal cual; las fechas absolutas, en milisegundos."""
    if t.startswith("now"):
        return t
    from datetime import datetime
    return str(int(datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() * 1000))


# En producción los datos vienen de la API de la EA, que a veces tarda más de 30 s en contestar
# (el conector marca Q=1 y reintenta): se da margen de sobra antes de dar un panel por vacío.
def grafana_con_datos(grafana, uid, env, opcionales=(), limite_s=600):
    """Espera a que todos los paneles tengan datos: tras arrancar, el relleno
    histórico tarda un par de minutos en llegar a todas las señales."""
    t0 = time.time()
    while True:
        vacios, total = paneles_vacios(grafana, uid, env, opcionales)
        if not vacios or time.time() - t0 > limite_s:
            break
        time.sleep(15)
    comprobar(f"todos los paneles de Grafana ({uid}) tienen datos", total > 0 and not vacios,
              ("sin datos: " + "; ".join(vacios)) if vacios else f"{total} paneles (a los {time.time() - t0:.0f} s)")


def paneles_vacios(grafana, uid, env, opcionales):
    """Cada panel del tablero, consultado igual que lo hace Grafana (su rango de
    tiempo, su consulta), tiene que devolver algún valor. Así se ve un «No data»
    sin abrir el navegador."""
    auth = (leer_env(env, "GRAFANA_ADMIN_USER", "admin"), leer_env(env, "GRAFANA_ADMIN_PASS"))
    c, d = pedir(f"{grafana}/api/dashboards/uid/{uid}", usuario=auth[0], clave=auth[1])
    if c != 200:
        return [f"el tablero {uid} no se sirve (código {c})"], 0
    tablero = d["dashboard"]
    vacios = []
    for panel in tablero.get("panels", []):
        if not panel.get("targets"):
            continue
        # Igual que Grafana: el tiempo relativo de un panel solo se aplica si el rango del tablero es relativo.
        relativo = panel.get("timeFrom") and tablero["time"]["from"].startswith("now")
        desde = "now-" + panel["timeFrom"] if relativo else tablero["time"]["from"]
        hasta = "now" if relativo else tablero["time"]["to"]
        cuerpo = {"from": a_ms(desde), "to": a_ms(hasta),
                  "queries": [{**t, "datasource": t.get("datasource"), "intervalMs": 60000, "maxDataPoints": 500} for t in panel["targets"]]}
        c, r = pedir(f"{grafana}/api/ds/query", "POST", cuerpo, usuario=auth[0], clave=auth[1])
        n = 0
        for res in ((r or {}).get("results") or {}).values():
            for marco in res.get("frames", []):
                valores = marco.get("data", {}).get("values", [])
                if len(valores) > 1:
                    n += sum(1 for x in valores[-1] if x is not None)
        if n == 0 and panel["id"] not in opcionales:
            vacios.append(panel["title"])
    return vacios, len(tablero.get("panels", []))


def estado_en_grafana(grafana, uid, env):
    """Último valor del panel «Estado hidrológico», con el rango del propio tablero."""
    auth = (leer_env(env, "GRAFANA_ADMIN_USER", "admin"), leer_env(env, "GRAFANA_ADMIN_PASS"))
    c, d = pedir(f"{grafana}/api/dashboards/uid/{uid}", usuario=auth[0], clave=auth[1])
    if c != 200:
        return None
    tablero = d["dashboard"]
    panel = next(p for p in tablero["panels"] if p["title"].startswith("Estado"))
    cuerpo = {"from": a_ms(tablero["time"]["from"]), "to": a_ms(tablero["time"]["to"]),
              "queries": [{**t, "intervalMs": 60000, "maxDataPoints": 500} for t in panel["targets"]]}
    c, r = pedir(f"{grafana}/api/ds/query", "POST", cuerpo, usuario=auth[0], clave=auth[1])
    for res in ((r or {}).get("results") or {}).values():
        for marco in res.get("frames", []):
            valores = [x for x in marco.get("data", {}).get("values", [[]])[-1] if x is not None]
            if valores:
                return valores[-1]
    return None


def senales(base):
    c, d = pedir(base + "/api/estado", usuario="admin", clave="admin-kent")
    return (d or {}).get("datos", {}).get("senales", {}) if c == 200 else {}


def comunes(base, modelos):
    c, _ = pedir(base + "/api/estado")
    comprobar("sin credenciales, 401", c == 401, f"código {c}")
    c, _ = pedir(base + "/api/salud", usuario="consulta", clave="consulta-kent")
    comprobar("rol usuario no ve la salud, 403", c == 403, f"código {c}")
    c, _ = pedir(base + "/api/estado", usuario="admin", clave="mala")
    comprobar("clave errónea, 401", c == 401, f"código {c}")
    c, d = pedir(base + "/api/maqueta", usuario="consulta", clave="consulta-kent")
    n = len((d or {}).get("datos", {}).get("elementos", [])) if c == 200 else 0
    comprobar("maqueta servida con sus elementos", c == 200 and n > 0, f"{n} elementos")
    for ruta in ("/web/vendor/three/build/three.module.js", "/maqueta/kent.gltf", "/maqueta/kent.bin"):
        c, _ = pedir(base + ruta)
        comprobar(f"el visor 3D se sirve sin Internet: {ruta}", c == 200, f"código {c}")
    c, d = pedir(modelos + "/openapi.json")
    comprobar("API de modelos documentada", c == 200 and "/modelos/MOD-002/ejecutar" in (d or {}).get("paths", {}), f"código {c}")
    c, d = pedir(modelos + "/modelos/MOD-001/simular", "POST", {"h0": 0.3, "lluvia_mm_15min": [2.0] * 8 + [0.0] * 16})
    comprobar("MOD-001 ejecutable por la API", c == 200 and len((d or {}).get("nivel_m", [])) > 0, f"código {c}")


def produccion(base="http://localhost:8000", modelos="http://localhost:8001", grafana="http://localhost:3000"):
    print("== Producción: datos en vivo de la Environment Agency ==")
    esperar("la interfaz responde", lambda: pedir(base + "/entrar")[0] == 200 and "200", 180, 5)
    comunes(base, modelos)

    def vb_real():
        m = senales(base).get("KENT_VB.level")
        return m and m.get("fuente", "EA") == "EA" and m.get("q") == 0 and f"Victoria Bridge {m['v']} m, Q=0, medido {m['ts']}"
    esperar("llega el nivel real de Victoria Bridge", vb_real, 600)

    def cuatro_estaciones():
        s = senales(base)
        tags = ["KENT_VB.level", "KENT_BOW.level", "SPRINT_SM.level", "MINT_MB.level"]
        return all(t in s for t in tags) and ", ".join(f"{t.split('.')[0]} Q={s[t]['q']}" for t in tags)
    esperar("llegan las cuatro estaciones", cuatro_estaciones, 300)

    def prevision():
        s = senales(base)
        p, e = s.get("GD.KENT_VB.level_pred_1h"), s.get("GD.KENT.state")
        return p and e and f"previsión a 1 h {p['v']} m, estado {e.get('texto')}"
    esperar("el gemelo publica previsión y estado", prevision, 900, 15)

    c, d = pedir(base + "/api/salud", usuario="admin", clave="admin-kent")
    vivos = {k: v.get("estado") for k, v in (d or {}).get("datos", {}).items()}
    comprobar("todos los servicios con latido", c == 200 and len(vivos) >= 5 and all(v == "vivo" for v in vivos.values()), json.dumps(vivos))
    c, d = pedir(base + "/api/historico?tag=KENT_VB.level&horas=48", usuario="consulta", clave="consulta-kent")
    n = len((d or {}).get("datos", []) or []) if c == 200 else 0
    comprobar("el historian guarda la serie (48 h)", n > 50, f"{n} puntos")
    c, d = pedir(grafana + "/api/health")
    comprobar("Grafana en marcha", c == 200, f"código {c}")
    # El panel 9 (muestras con K distinto de 0) puede estar vacío con razón: significa que no hay anomalías.
    grafana_con_datos(grafana, "kent", ".env", opcionales=(9,))


def ensayo(base="http://localhost:8100", modelos="http://localhost:8101", grafana="http://localhost:3100"):
    print("== Ensayo: crecida real del 30/11 reproducida a 120x ==")
    esperar("la interfaz de ensayo responde", lambda: pedir(base + "/entrar")[0] == 200 and "200", 180, 5)
    comunes(base, modelos)
    vistos = []

    def llega_aviso():
        e = senales(base).get("GD.KENT.state")
        if e and (not vistos or vistos[-1] != e.get("texto")):
            vistos.append(e.get("texto"))
            print(f"      estado: {e.get('texto')} (medida de {e.get('ts')})", flush=True)
        return e and e.get("v", 0) >= 2 and " → ".join(vistos)
    esperar("el gemelo pasa a AVISO durante la crecida", llega_aviso, 900, 5)

    c, d = pedir(base + "/api/estado", usuario="guardia", clave="guardia-kent")
    rec = (d or {}).get("datos", {}).get("recomendacion") or {}
    comprobar("hay recomendación con fundamentos", bool(rec.get("id")) and len(rec.get("fundamentos", [])) >= 4,
              f"{rec.get('estado_texto')}: {(rec.get('v') or '')[:80]}")
    if rec.get("id"):
        c, d = pedir(f"{base}/api/recomendacion/{rec['id']}/respuesta", "POST",
                     {"decision": "aceptada", "comentario": "prueba automática en GitHub Actions"},
                     usuario="guardia", clave="guardia-kent")
        comprobar("el técnico de guardia acepta la recomendación (lazo de retorno)", c == 200, f"código {c}")
        plan = ((d or {}).get("datos") or {}).get("actuacion") or {}
        tareas = [t["id"] for t in plan.get("tareas", [])]
        comprobar("al aceptar se abre el plan de actuación", "barreras_prep" in tareas, f"{plan.get('estado')}: {', '.join(tareas)}")
        c, _ = pedir(base + "/api/actuacion/tareas/barreras_prep", "POST", {}, usuario="guardia", clave="guardia-kent")
        c2, d2 = pedir(base + "/api/maqueta", usuario="guardia", clave="guardia-kent")
        barreras = ((d2 or {}).get("datos") or {}).get("barreras")
        comprobar("la tarea se marca y la maqueta ve las barreras", c == 200 and barreras == "preparadas", f"código {c}, barreras {barreras}")

    grafana_con_datos(grafana, "kent-ensayo", ".env.dev", opcionales=(9,))

    def misma_vista():
        g, e = estado_en_grafana(grafana, "kent-ensayo", ".env.dev"), (senales(base).get("GD.KENT.state") or {}).get("v")
        return g is not None and e is not None and int(g) == int(e) and f"estado {int(e)} en la interfaz y en Grafana"
    esperar("Grafana y la interfaz muestran el mismo estado", misma_vista, 60, 5)

    # Paso 5 de la demo: corte de comunicación provocado en Bowston.
    c, _ = pedir(base + "/api/ensayo", "POST", {"tag": "KENT_BOW.level", "modo": "corte", "duracion_s": 300},
                 usuario="admin", clave="admin-kent")
    comprobar("el administrador provoca un corte en Bowston", c == 200, f"código {c}")

    def bowston_q1():
        m = senales(base).get("KENT_BOW.level") or {}
        return m.get("q") == 1 and f"Bowston Q=1 ({m.get('motivo')})"
    esperar("Bowston pasa a Q=1", bowston_q1, 120, 3)

    def variante_reducida():
        p = senales(base).get("GD.KENT_VB.level_pred_1h") or {}
        return p.get("variante") == "reducido" and f"previsión {p.get('v')} m con la variante reducida"
    esperar("la previsión sigue, con la variante reducida", variante_reducida, 120, 3)

    def fm01():
        c, d = pedir(base + "/api/alertas", usuario="admin", clave="admin-kent")
        t = [a.get("titulo", "") for a in (d or {}).get("datos", []) if "FM-01" in a.get("titulo", "")]
        return t and t[0]
    esperar("MOD-004 diagnostica FM-01", fm01, 120, 3)
    pedir(base + "/api/ensayo", "POST", {"tag": "KENT_BOW.level", "modo": "fin"}, usuario="admin", clave="admin-kent")


if __name__ == "__main__":
    modo = sys.argv[1] if len(sys.argv) > 1 else "produccion"
    {"produccion": produccion, "ensayo": ensayo}[modo]()
    print(f"\n{len(FALLOS)} fallos" + (": " + "; ".join(FALLOS) if FALLOS else ""))
    sys.exit(len(FALLOS))
