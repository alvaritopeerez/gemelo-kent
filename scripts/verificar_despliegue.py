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
            texto = r.read().decode()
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


def ensayo(base="http://localhost:8100", modelos="http://localhost:8101"):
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


if __name__ == "__main__":
    modo = sys.argv[1] if len(sys.argv) > 1 else "produccion"
    {"produccion": produccion, "ensayo": ensayo}[modo]()
    print(f"\n{len(FALLOS)} fallos" + (": " + "; ".join(FALLOS) if FALLOS else ""))
    sys.exit(len(FALLOS))
