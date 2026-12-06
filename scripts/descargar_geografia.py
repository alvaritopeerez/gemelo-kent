"""Descarga la geografía real de la cuenca para la maqueta 3D y las
bibliotecas del visor, para que la maqueta no dependa de Internet.

  * OpenStreetMap (Overpass API, licencia ODbL): trazado del Kent, el Sprint
    y el Mint, lámina de agua en Kendal, edificios del centro, carreteras,
    ferrocarril, bosques y suelo urbano.
  * Relieve: Terrain Tiles de AWS Open Data (formato Terrarium), que reúne
    SRTM, EU-DEM y otros modelos de elevación públicos.
  * three.js r170 (licencia MIT) y los complementos que usa el visor.

Solo usa la biblioteca estándar. Lo lanza el flujo de GitHub Actions
«Descargar la geografía de la maqueta»; maqueta/generar_gltf.py convierte
lo descargado en kent.gltf.

Uso: python scripts/descargar_geografia.py
"""

from __future__ import annotations

import json
import math
import posixpath
import re
import struct
import sys
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
GEO = RAIZ / "maqueta" / "geografia"
VENDOR = RAIZ / "servicios" / "web" / "vendor" / "three"
AGENTE = {"User-Agent": "gemelo-kent/1.0 (proyecto academico UIE; https://github.com/alvaritopeerez/gemelo-kent)"}

# Cuenca visible: del pluviómetro del alto Kent (norte) a Kendal (sur)
S, O, N, E = 54.312, -2.865, 54.452, -2.680
VB = (54.3306, -2.7423)  # Victoria Bridge
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]


def pedir(url, datos=None, intentos=4):
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, data=datos, headers=AGENTE)
            with urllib.request.urlopen(req, timeout=180) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            print(f"  intento {i + 1} fallido: {e}", flush=True)
            time.sleep(10 * (i + 1))
    raise RuntimeError(f"no se pudo descargar {url}")


def overpass(consulta):
    cuerpo = urllib.parse.urlencode({"data": f"[out:json][timeout:170];{consulta}"}).encode()
    for url in OVERPASS:
        try:
            return json.loads(pedir(url, cuerpo, intentos=2))
        except Exception as e:  # noqa: BLE001
            print(f"  {url} no responde: {e}")
    raise RuntimeError("Overpass no responde")


def geometrias(respuesta):
    """Lista de (etiquetas, [[lat, lon], ...]) para vías y miembros exteriores de relaciones."""
    salida = []
    for el in respuesta.get("elements", []):
        if el["type"] == "way" and el.get("geometry"):
            salida.append((el.get("tags", {}), [[round(p["lat"], 5), round(p["lon"], 5)] for p in el["geometry"]]))
        elif el["type"] == "relation":
            for m in el.get("members", []):
                if m.get("role") in ("outer", "") and m.get("geometry"):
                    salida.append((el.get("tags", {}), [[round(p["lat"], 5), round(p["lon"], 5)] for p in m["geometry"]]))
    return salida


def osm():
    caja = f"({S},{O},{N},{E})"
    print("OSM: ríos")
    rios = [{"nombre": t.get("name", ""), "p": g} for t, g in geometrias(overpass(
        f'way["waterway"="river"]["name"~"River (Kent|Sprint|Mint)"]{caja};out geom;'))]
    print("OSM: arroyos")
    arroyos = [{"p": g} for t, g in geometrias(overpass(f'way["waterway"="stream"]{caja};out geom;'))]
    print("OSM: lámina de agua")
    agua = [{"p": g} for t, g in geometrias(overpass(
        f'(way["natural"="water"]{caja};relation["natural"="water"]{caja};way["waterway"="riverbank"]{caja};);out geom;'))]
    print("OSM: edificios del centro de Kendal")
    edificios = []
    for t, g in geometrias(overpass(f'way["building"](around:1300,{VB[0]},{VB[1]});out geom;')):
        h = None
        try:
            h = float(str(t.get("height", "")).replace("m", "").strip())
        except ValueError:
            pass
        if h is None and t.get("building:levels", "").replace(".", "", 1).isdigit():
            h = 3.0 * float(t["building:levels"]) + 1.5
        edificios.append({"p": g, "h": round(h, 1) if h else None, "tipo": t.get("building", "yes")})
    print("OSM: carreteras y ferrocarril")
    viales = [{"tipo": t.get("highway") or "rail", "p": g} for t, g in geometrias(overpass(
        f'(way["highway"~"^(motorway|trunk|primary|secondary|tertiary)$"]{caja};'
        f'way["highway"~"^(residential|unclassified|living_street)$"](around:1500,{VB[0]},{VB[1]});'
        f'way["railway"="rail"]{caja};);out geom;'))]
    print("OSM: bosques y suelo urbano")
    cubiertas = [{"tipo": "bosque" if (t.get("landuse") == "forest" or t.get("natural") == "wood") else "urbano", "p": g}
                 for t, g in geometrias(overpass(
                     f'(way["landuse"="forest"]{caja};way["natural"="wood"]{caja};relation["natural"="wood"]{caja};'
                     f'relation["landuse"="forest"]{caja};way["landuse"~"^(residential|commercial|retail|industrial)$"]{caja};);out geom;'))]
    datos = {"fuente": "© colaboradores de OpenStreetMap, licencia ODbL (openstreetmap.org/copyright)",
             "fecha": time.strftime("%Y-%m-%d"), "caja": [S, O, N, E], "rios": rios, "arroyos": arroyos, "agua": agua,
             "edificios": edificios, "viales": viales, "cubiertas": cubiertas}
    (GEO / "osm.json").write_text(json.dumps(datos, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"  {len(rios)} tramos de río, {len(arroyos)} arroyos, {len(agua)} láminas de agua, {len(edificios)} edificios, "
          f"{len(viales)} viales, {len(cubiertas)} cubiertas")


# ---------------------------------------------------------------- relieve
def png_rgb(datos):
    """Decodifica un PNG de 8 bits RGB o RGBA sin entrelazar (lo justo para los Terrain Tiles)."""
    assert datos[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, ancho, alto, canales = 8, b"", 0, 0, 3
    while pos < len(datos):
        n, tipo = struct.unpack(">I4s", datos[pos:pos + 8])
        cuerpo = datos[pos + 8:pos + 8 + n]
        if tipo == b"IHDR":
            ancho, alto, prof, color, _, _, entre = struct.unpack(">IIBBBBB", cuerpo)
            assert prof == 8 and color in (2, 6) and entre == 0, "PNG no soportado"
            canales = 3 if color == 2 else 4
        elif tipo == b"IDAT":
            idat += cuerpo
        pos += 12 + n
    crudo = zlib.decompress(idat)
    fila = ancho * canales
    salida, previa, i = [], bytearray(fila), 0
    for _ in range(alto):
        filtro, linea = crudo[i], bytearray(crudo[i + 1:i + 1 + fila])
        i += 1 + fila
        for x in range(fila):
            a = linea[x - canales] if x >= canales else 0
            b = previa[x]
            c = previa[x - canales] if x >= canales else 0
            if filtro == 1:
                linea[x] = (linea[x] + a) & 255
            elif filtro == 2:
                linea[x] = (linea[x] + b) & 255
            elif filtro == 3:
                linea[x] = (linea[x] + (a + b) // 2) & 255
            elif filtro == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                linea[x] = (linea[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        salida.append(bytes(linea))
        previa = linea
    return ancho, alto, canales, salida


def tesela(lat, lon, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def relieve(z=12, paso_m=50):
    x0, y1 = tesela(S, O, z)
    x1, y0 = tesela(N, E, z)
    teselas = {}
    for tx in range(int(x0), int(x1) + 1):
        for ty in range(int(y0), int(y1) + 1):
            print(f"relieve: tesela {z}/{tx}/{ty}")
            w, h, c, filas = png_rgb(pedir(f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{tx}/{ty}.png"))
            teselas[(tx, ty)] = (w, c, filas)

    def altura(lat, lon):
        x, y = tesela(lat, lon, z)
        tx, ty = int(x), int(y)
        w, c, filas = teselas[(tx, ty)]
        px, py = min(w - 1, int((x - tx) * w)), min(w - 1, int((y - ty) * w))
        r, g, b = filas[py][px * c:px * c + 3]
        return r * 256 + g + b / 256 - 32768

    nx = int((E - O) * 111320 * math.cos(math.radians((S + N) / 2)) / paso_m) + 1
    ny = int((N - S) * 111320 / paso_m) + 1
    alturas = [round(altura(S + (N - S) * j / (ny - 1), O + (E - O) * i / (nx - 1)), 1)
               for j in range(ny) for i in range(nx)]
    datos = {"fuente": "Terrain Tiles (AWS Open Data, formato Terrarium; SRTM, EU-DEM y otros)", "fecha": time.strftime("%Y-%m-%d"),
             "caja": [S, O, N, E], "nx": nx, "ny": ny, "orden": "filas de sur a norte, columnas de oeste a este",
             "alturas_m": alturas}
    (GEO / "relieve.json").write_text(json.dumps(datos, separators=(",", ":")), encoding="utf-8")
    print(f"  malla de {nx} x {ny} puntos cada {paso_m} m; de {min(alturas):.0f} a {max(alturas):.0f} m")


# ---------------------------------------------------------------- three.js
def three(version="0.170.0"):
    base = f"https://cdn.jsdelivr.net/npm/three@{version}/"
    pendientes = ["build/three.module.js", "examples/jsm/loaders/GLTFLoader.js", "examples/jsm/controls/OrbitControls.js",
                  "examples/jsm/renderers/CSS2DRenderer.js", "LICENSE"]
    hechos = set()
    while pendientes:
        ruta = pendientes.pop()
        if ruta in hechos:
            continue
        hechos.add(ruta)
        print(f"three.js: {ruta}")
        texto = pedir(base + ruta)
        destino = VENDOR / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(texto)
        if ruta.endswith(".js"):
            # Las importaciones relativas también se descargan; 'three' se resuelve con el importmap.
            for dep in re.findall(rb"""(?:from|import)\s*['"](\.{1,2}/[^'"]+)['"]""", texto):
                pendientes.append(posixpath.normpath(posixpath.join(posixpath.dirname(ruta), dep.decode())))
    print(f"  {len(hechos)} ficheros en {VENDOR.relative_to(RAIZ)}")


if __name__ == "__main__":
    GEO.mkdir(parents=True, exist_ok=True)
    partes = sys.argv[1:] or ["three", "osm", "relieve"]
    if "three" in partes:
        three()
    if "osm" in partes:
        osm()
    if "relieve" in partes:
        relieve()
