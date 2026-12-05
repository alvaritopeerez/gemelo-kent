"""Genera la maqueta 3D (glTF 2.0) a partir de maqueta/estructura.json.

La estructura manda y la geometría se cuelga de ella (guía 4.6): cada nodo
del glTF se llama como la marca funcional del elemento y lleva en `extras`
su identificador, su tipo y sus tags. El visor web lee esos `extras` para
colorear cada estación según la calidad de sus datos.

Coordenadas locales en metros con origen en Victoria Bridge: X al este,
Y arriba, Z al sur. La geometría es esquemática (cajas y tramos rectos).

Uso: python maqueta/generar_gltf.py  ->  maqueta/kent.gltf
"""

from __future__ import annotations

import base64
import json
import math
import struct
from pathlib import Path

AQUI = Path(__file__).resolve().parent
M_POR_GRADO = 111320.0

# Cubo unidad centrado en el origen, con normales por cara (24 vértices).
CARAS = [((1, 0, 0), (0, 1, 0), (0, 0, 1)), ((-1, 0, 0), (0, 1, 0), (0, 0, -1)),
         ((0, 1, 0), (0, 0, 1), (1, 0, 0)), ((0, -1, 0), (0, 0, -1), (1, 0, 0)),
         ((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (-1, 0, 0), (0, 1, 0))]


def cubo():
    pos, nor, idx = [], [], []
    for n, u, v in CARAS:
        base = len(pos)
        for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            pos.append(tuple(0.5 * (n[i] + a * u[i] + b * v[i]) for i in range(3)))
            nor.append(n)
        # sentido antihorario visto desde fuera
        cruz = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        if sum(c * m for c, m in zip(cruz, n)) > 0:
            idx += [base, base + 1, base + 2, base, base + 2, base + 3]
        else:
            idx += [base, base + 2, base + 1, base, base + 3, base + 2]
    return pos, nor, idx


def local(lat, lon, o):
    x = (lon - o["lon"]) * M_POR_GRADO * math.cos(math.radians(o["lat"]))
    z = -(lat - o["lat"]) * M_POR_GRADO
    return x, z


def main():
    est = json.loads((AQUI / "estructura.json").read_text(encoding="utf-8"))
    o = est["origen_coordenadas"]
    elementos = {e["id"]: e for e in est["elementos"]}
    aux = est["puntos_auxiliares"]

    pos, nor, idx = cubo()
    bin_pos = b"".join(struct.pack("<3f", *p) for p in pos)
    bin_nor = b"".join(struct.pack("<3f", *n) for n in nor)
    bin_idx = b"".join(struct.pack("<H", i) for i in idx)
    datos = bin_pos + bin_nor + bin_idx
    buffer = {"byteLength": len(datos),
              "uri": "data:application/octet-stream;base64," + base64.b64encode(datos).decode()}
    vistas = [{"buffer": 0, "byteOffset": 0, "byteLength": len(bin_pos), "target": 34962},
              {"buffer": 0, "byteOffset": len(bin_pos), "byteLength": len(bin_nor), "target": 34962},
              {"buffer": 0, "byteOffset": len(bin_pos) + len(bin_nor), "byteLength": len(bin_idx), "target": 34963}]
    accesores = [
        {"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
         "min": [-0.5, -0.5, -0.5], "max": [0.5, 0.5, 0.5]},
        {"bufferView": 1, "componentType": 5126, "count": len(nor), "type": "VEC3"},
        {"bufferView": 2, "componentType": 5123, "count": len(idx), "type": "SCALAR"},
    ]
    colores = {"estacion": [0.12, 0.31, 0.47, 1], "pluviometro": [0.18, 0.55, 0.6, 1], "rio": [0.42, 0.66, 0.86, 1],
               "terreno": [0.83, 0.87, 0.80, 1], "proteccion": [0.75, 0.2, 0.2, 1]}
    materiales, mallas, mat_idx = [], [], {}
    for nombre, c in colores.items():
        mat_idx[nombre] = len(materiales)
        materiales.append({"name": nombre, "pbrMetallicRoughness": {"baseColorFactor": c, "metallicFactor": 0.0,
                                                                     "roughnessFactor": 0.8}})
        mallas.append({"name": f"caja_{nombre}", "primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1},
                                                                 "indices": 2, "material": mat_idx[nombre]}]})

    nodos = [{"name": "KNT", "children": [], "extras": {"id": "KNT", "tipo": "activo",
                                                        "nombre": elementos["KNT"]["nombre"]}}]
    hijos = nodos[0]["children"]

    def anadir(nodo):
        nodos.append(nodo)
        hijos.append(len(nodos) - 1)

    # Terreno de referencia
    anadir({"name": "terreno", "mesh": mat_idx["terreno"], "translation": [-2500, -30, -5000],
            "scale": [16000, 20, 20000], "extras": {"tipo": "referencia"}})

    # Equipos con posición
    for e in est["elementos"]:
        if "lat" not in e:
            continue
        x, z = local(e["lat"], e["lon"], o)
        if e["id"].startswith("PLU-"):
            malla, escala, y = mat_idx["pluviometro"], [350, 900, 350], 450
        elif e["id"].startswith("EST-"):
            malla, escala, y = mat_idx["estacion"], [520, 600, 520], 300
        else:
            malla, escala, y = mat_idx["proteccion"], [600, 250, 250], 125
        anadir({"name": e["id"], "mesh": malla, "translation": [round(x, 1), y, round(z, 1)], "scale": escala,
                "extras": {"id": e["id"], "tipo": "equipo", "nombre": e["nombre"], "padre": e["padre"],
                           "tags": e.get("tags", [])}})

    # Tramos de río esquemáticos
    def coords(pid):
        p = elementos.get(pid) or aux[pid]
        return local(p["lat"], p["lon"], o)

    for tramo in est["tramos"]:
        pts = [coords(p) for p in tramo["puntos"]]
        for i, (a, b) in enumerate(zip(pts, pts[1:])):
            dx, dz = b[0] - a[0], b[1] - a[1]
            largo = math.hypot(dx, dz)
            theta = math.atan2(-dz, dx)
            anadir({"name": f"{tramo['id']}-{i + 1}", "mesh": mat_idx["rio"],
                    "translation": [round((a[0] + b[0]) / 2, 1), 5, round((a[1] + b[1]) / 2, 1)],
                    "rotation": [0, math.sin(theta / 2), 0, math.cos(theta / 2)],
                    "scale": [round(largo, 1), 30, 140],
                    "extras": {"id": tramo["id"], "tipo": "tramo", "rio": tramo["rio"]}})

    gltf = {"asset": {"version": "2.0", "generator": "gemelo-kent/maqueta/generar_gltf.py",
                      "extras": {"version_estructura": est["version"], "nota": est["nota"]}},
            "scene": 0, "scenes": [{"name": "Kendal", "nodes": [0]}], "nodes": nodos, "meshes": mallas,
            "materials": materiales, "accessors": accesores, "bufferViews": vistas, "buffers": [buffer]}
    (AQUI / "kent.gltf").write_text(json.dumps(gltf, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"kent.gltf: {len(nodos)} nodos, {len(hijos)} hijos de KNT")


if __name__ == "__main__":
    main()
