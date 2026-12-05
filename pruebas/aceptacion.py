"""Pruebas de aceptación contra el gemelo en marcha (no son de pytest).
Se ejecutan dentro del contenedor de servicios y dejan la evidencia en la salida:

  python pruebas/aceptacion.py estado
  python pruebas/aceptacion.py alertas 15
  python pruebas/aceptacion.py ensayo KENT_BOW.level corte 300
  python pruebas/aceptacion.py ensayo KENT_VB.level salto 300 0.8
  python pruebas/aceptacion.py ensayo KENT_BOW.level fin
  python pruebas/aceptacion.py recomendacion aceptada "comentario"
  python pruebas/aceptacion.py roles
"""

from __future__ import annotations

import json
import os
import sys

import requests

URL = os.environ.get("URL_GEMELO", "http://localhost:8000")
ADMIN = (os.environ.get("USUARIO_PRUEBA", "admin"), os.environ.get("CLAVE_PRUEBA", "admin-kent"))


def get(ruta, auth=ADMIN):
    r = requests.get(URL + ruta, auth=auth, timeout=10)
    return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text)


def post(ruta, cuerpo, auth=ADMIN):
    r = requests.post(URL + ruta, json=cuerpo, auth=auth, timeout=10)
    return r.status_code, r.json()


def main(a):
    if a[0] == "estado":
        _, d = get("/api/estado")
        for t, m in sorted(d["datos"]["senales"].items()):
            if t != "GD.KENT.recommendation":
                print(f"{t:32s} v={m.get('v')!s:8s} q={m.get('q')} k={m.get('k')} ts={m.get('ts')} {m.get('motivo') or ''} {'ENSAYO' if m.get('ensayo') else ''}")
        r = d["datos"].get("recomendacion") or {}
        print("RECOMENDACION:", r.get("estado_texto"), "|", r.get("v"))
        for f in r.get("fundamentos", []):
            print("   -", f)
    elif a[0] == "alertas":
        _, d = get(f"/api/alertas?limite={a[1] if len(a) > 1 else 10}")
        for x in d["datos"]:
            print(f"{x['ts']} [{x['categoria']}/{x['gravedad']}] {x['titulo']} :: {x['detalle'][:160]}")
    elif a[0] == "ensayo":
        cuerpo = {"tag": a[1], "modo": a[2], "duracion_s": float(a[3]) if len(a) > 3 else 300,
                  "valor": float(a[4]) if len(a) > 4 else 0.0}
        print(post("/api/ensayo", cuerpo))
    elif a[0] == "recomendacion":
        _, d = get("/api/estado")
        rid = (d["datos"].get("recomendacion") or {}).get("id")
        print(post(f"/api/recomendacion/{rid}/respuesta", {"decision": a[1], "comentario": a[2] if len(a) > 2 else ""},
                   auth=("guardia", os.environ.get("CLAVE_GUARDIA", "guardia-kent"))))
    elif a[0] == "roles":
        for u, c in (("consulta", "consulta-kent"), ("guardia", "guardia-kent"), ("admin", "admin-kent")):
            print(u, "salud:", get("/api/salud", (u, c))[0], "ensayo:", post("/api/ensayo", {"tag": "KENT_VB.level", "modo": "fin"}, (u, c))[0],
                  "alertas visibles:", len(get("/api/alertas?limite=500", (u, c))[1]["datos"]))
        print("sin credenciales:", get("/api/estado", None)[0], "| clave errónea:", get("/api/estado", ("admin", "x"))[0])
    elif a[0] == "auditoria":
        _, d = get("/api/auditoria?limite=15")
        for x in d["datos"]:
            print(json.dumps(x, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
