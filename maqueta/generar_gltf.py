"""Genera la maqueta 3D (glTF 2.0) a partir de maqueta/estructura.json y de la
geografía real de la cuenca (maqueta/geografia/, ver scripts/descargar_geografia.py).

La estructura manda y la geometría se cuelga de ella (guía 4.6): cada equipo
del glTF es un nodo con el nombre de su marca funcional y lleva en `extras`
su identificador, su tipo y sus tags. El visor web lee esos `extras` para
colorear cada estación según la calidad de sus datos y para colgar de ella
la regla de nivel en vivo.

Lo que se dibuja:
  * relieve de la cuenca (Terrain Tiles, malla de 50 m), con bosques y suelo
    urbano de OpenStreetMap teñidos sobre él;
  * el Kent, el Sprint y el Mint con su trazado real; el tramo urbano del Kent
    en Kendal es un nodo aparte (KNT-URB) que el visor colorea según el estado;
  * edificios del centro de Kendal, carreteras y ferrocarril (OpenStreetMap);
  * las estaciones, los pluviómetros y el punto de protección, en su posición
    publicada por la Environment Agency.

Coordenadas locales en metros con origen en Victoria Bridge: X al este, Y
arriba, Z al sur. La altura se exagera EXAGERACION veces para que el valle se
lea en pantalla. Si falta la geografía, se genera la maqueta esquemática.

Uso: python maqueta/generar_gltf.py  ->  maqueta/kent.gltf + maqueta/kent.bin
"""

from __future__ import annotations

import json
import math
import random
import struct
from array import array
from pathlib import Path

AQUI = Path(__file__).resolve().parent
GEO = AQUI / "geografia"
M_POR_GRADO = 111320.0
EXAGERACION = 1.5
RADIO_URBANO_M = 1700  # tramo del Kent que se colorea con el estado del gemelo

ANCHO_RIO = {"Kent": 34.0, "Sprint": 20.0, "Mint": 22.0}
RADIO_RIBERA_M = 650     # centro de Kendal alrededor del punto de protección
DISTANCIA_RIBERA_M = 70  # edificios a menos de esto del eje del Kent: «calles ribereñas»
RADIO_BARRERAS_M = 230   # tramo de orilla que cubren las barreras temporales
ALTO_BARRERA = 26.0      # exagerado, como el resto de alturas de la maqueta, para que se vea desde la vista de Kendal
ANCHO_VIAL = {"motorway": 22, "trunk": 18, "primary": 14, "secondary": 11, "tertiary": 9,
              "residential": 6, "unclassified": 6, "living_street": 5, "rail": 7}
ALTURA_EDIFICIO = {"house": 7, "detached": 7.5, "semidetached_house": 7.5, "terrace": 8, "residential": 9,
                   "apartments": 12, "bungalow": 4.5, "church": 16, "cathedral": 20, "commercial": 10, "retail": 8,
                   "industrial": 9, "warehouse": 9, "school": 9, "garage": 3, "garages": 3, "shed": 3, "hut": 3}


# ------------------------------------------------------------------ glTF
class Gltf:
    def __init__(self):
        self.bin = bytearray()
        self.vistas, self.accesores, self.mallas, self.materiales, self.nodos = [], [], [], [], []
        self.mat = {}

    def _vista(self, datos: bytes, objetivo):
        while len(self.bin) % 4:
            self.bin.append(0)
        self.vistas.append({"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(datos), "target": objetivo})
        self.bin += datos
        return len(self.vistas) - 1

    def _accesor(self, valores: array, tipo, componentes, objetivo, minmax=False):
        v = self._vista(valores.tobytes(), objetivo)
        n = len(valores) // componentes
        a = {"bufferView": v, "componentType": {"f": 5126, "I": 5125, "H": 5123}[valores.typecode], "count": n, "type": tipo}
        if minmax:
            a["min"] = [min(valores[i::componentes]) for i in range(componentes)]
            a["max"] = [max(valores[i::componentes]) for i in range(componentes)]
        self.accesores.append(a)
        return len(self.accesores) - 1

    def material(self, nombre, color, rugosidad=0.9, doble=False, transparente=None, vertices=False):
        if nombre in self.mat:
            return self.mat[nombre]
        m = {"name": nombre, "pbrMetallicRoughness": {"baseColorFactor": list(color), "metallicFactor": 0.0,
                                                       "roughnessFactor": rugosidad}, "doubleSided": doble}
        if transparente:
            m["alphaMode"] = "BLEND"
        self.materiales.append(m)
        self.mat[nombre] = len(self.materiales) - 1
        return self.mat[nombre]

    def malla(self, nombre, geo, material):
        if not geo.idx:
            return None
        atributos = {"POSITION": self._accesor(geo.pos, "VEC3", 3, 34962, minmax=True),
                     "NORMAL": self._accesor(geo.nor, "VEC3", 3, 34962)}
        if geo.col:
            atributos["COLOR_0"] = self._accesor(geo.col, "VEC3", 3, 34962)
        idx = array("I", geo.idx) if len(geo.pos) // 3 > 65535 else array("H", geo.idx)
        self.mallas.append({"name": nombre, "primitives": [{"attributes": atributos, "indices": self._accesor(idx, "SCALAR", 1, 34963),
                                                             "material": material}]})
        return len(self.mallas) - 1

    def guardar(self, ruta_gltf: Path, asset_extras: dict, raiz: int):
        ruta_bin = ruta_gltf.with_suffix(".bin")
        ruta_bin.write_bytes(bytes(self.bin))
        g = {"asset": {"version": "2.0", "generator": "gemelo-kent/maqueta/generar_gltf.py", "extras": asset_extras},
             "scene": 0, "scenes": [{"name": "Kendal", "nodes": [raiz]}], "nodes": self.nodos, "meshes": self.mallas,
             "materials": self.materiales, "accessors": self.accesores, "bufferViews": self.vistas,
             "buffers": [{"byteLength": len(self.bin), "uri": ruta_bin.name}]}
        ruta_gltf.write_text(json.dumps(g, ensure_ascii=False, indent=1), encoding="utf-8")


class Geo:
    """Geometría acumulada: posiciones, normales, colores por vértice e índices."""

    def __init__(self, colores=False):
        self.pos, self.nor, self.idx = array("f"), array("f"), []
        self.col = array("f") if colores else None

    def vertice(self, p, n, c=None):
        self.pos.extend(p)
        self.nor.extend(n)
        if self.col is not None:
            self.col.extend(c or (1, 1, 1))
        return len(self.pos) // 3 - 1

    def triangulo(self, a, b, c):
        self.idx += [a, b, c]


# ------------------------------------------------------------------ geografía
class Terreno:
    def __init__(self, rel):
        self.s, self.o, self.n, self.e = rel["caja"]
        self.nx, self.ny, self.h = rel["nx"], rel["ny"], rel["alturas_m"]

    def altura(self, lat, lon):
        fx = (lon - self.o) / (self.e - self.o) * (self.nx - 1)
        fy = (lat - self.s) / (self.n - self.s) * (self.ny - 1)
        fx, fy = min(max(fx, 0), self.nx - 1.001), min(max(fy, 0), self.ny - 1.001)
        i, j = int(fx), int(fy)
        dx, dy = fx - i, fy - j
        h = self.h
        a, b = h[j * self.nx + i], h[j * self.nx + i + 1]
        c, d = h[(j + 1) * self.nx + i], h[(j + 1) * self.nx + i + 1]
        return (a * (1 - dx) + b * dx) * (1 - dy) + (c * (1 - dx) + d * dx) * dy


class Plano:
    """Paso de latitud y longitud a metros locales con origen en Victoria Bridge."""

    def __init__(self, origen, terreno):
        self.lat0, self.lon0 = origen["lat"], origen["lon"]
        self.kx = M_POR_GRADO * math.cos(math.radians(self.lat0))
        self.t = terreno
        self.h0 = terreno.altura(self.lat0, self.lon0) if terreno else 0.0

    def xz(self, lat, lon):
        return (lon - self.lon0) * self.kx, -(lat - self.lat0) * M_POR_GRADO

    def latlon(self, x, z):
        return self.lat0 - z / M_POR_GRADO, self.lon0 + x / self.kx

    def y(self, lat, lon, encima=0.0):
        if not self.t:
            return encima
        return (self.t.altura(lat, lon) - self.h0) * EXAGERACION + encima


def dentro(px, py, poligono):
    c = False
    j = len(poligono) - 1
    for i in range(len(poligono)):
        xi, yi = poligono[i]
        xj, yj = poligono[j]
        if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            c = not c
        j = i
    return c


def mezclar(a, b, t):
    return tuple(a[k] + (b[k] - a[k]) * t for k in range(3))


def color_altura(h):
    tramos = [(0, (0.47, 0.62, 0.36)), (80, (0.52, 0.65, 0.38)), (180, (0.62, 0.66, 0.42)),
              (320, (0.64, 0.60, 0.45)), (480, (0.60, 0.57, 0.52)), (700, (0.70, 0.69, 0.67))]
    for (h0, c0), (h1, c1) in zip(tramos, tramos[1:]):
        if h <= h1:
            return mezclar(c0, c1, max(0.0, (h - h0) / (h1 - h0)))
    return tramos[-1][1]


def terreno_malla(t: Terreno, pl: Plano, cubiertas):
    geo = Geo(colores=True)
    nx, ny = t.nx, t.ny
    lats = [t.s + (t.n - t.s) * j / (ny - 1) for j in range(ny)]
    lons = [t.o + (t.e - t.o) * i / (nx - 1) for i in range(nx)]
    tipo = [None] * (nx * ny)
    for c in cubiertas:
        pol = [(lon, lat) for lat, lon in c["p"]]
        if len(pol) < 4:
            continue
        la = [p[1] for p in pol]
        lo = [p[0] for p in pol]
        j0 = max(0, int((min(la) - t.s) / (t.n - t.s) * (ny - 1)))
        j1 = min(ny - 1, int((max(la) - t.s) / (t.n - t.s) * (ny - 1)) + 1)
        i0 = max(0, int((min(lo) - t.o) / (t.e - t.o) * (nx - 1)))
        i1 = min(nx - 1, int((max(lo) - t.o) / (t.e - t.o) * (nx - 1)) + 1)
        for j in range(j0, j1 + 1):
            for i in range(i0, i1 + 1):
                if tipo[j * nx + i] != "urbano" and dentro(lons[i], lats[j], pol):
                    tipo[j * nx + i] = c["tipo"]
    paso_x = (t.e - t.o) / (nx - 1) * pl.kx
    paso_z = (t.n - t.s) / (ny - 1) * M_POR_GRADO
    rnd = random.Random(7)
    for j in range(ny):
        for i in range(nx):
            h = t.h[j * nx + i]
            x, z = pl.xz(lats[j], lons[i])
            y = (h - pl.h0) * EXAGERACION
            hx = (t.h[j * nx + min(i + 1, nx - 1)] - t.h[j * nx + max(i - 1, 0)]) * EXAGERACION / (2 * paso_x)
            hz = (t.h[min(j + 1, ny - 1) * nx + i] - t.h[max(j - 1, 0) * nx + i]) * EXAGERACION / (2 * paso_z)
            # z crece hacia el sur y j hacia el norte: la pendiente en z cambia de signo
            n = (-hx, 1.0, hz)
            m = math.sqrt(sum(k * k for k in n))
            c = color_altura(h)
            if tipo[j * nx + i] == "bosque":
                c = mezclar(c, (0.24, 0.38, 0.22), 0.75)
            elif tipo[j * nx + i] == "urbano":
                c = mezclar(c, (0.72, 0.71, 0.69), 0.7)
            f = 0.96 + 0.08 * rnd.random()
            geo.vertice((x, y, z), (n[0] / m, n[1] / m, n[2] / m), tuple(min(1, k * f) for k in c))
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i, (j + 1) * nx + i + 1
            # Vistos desde arriba (Y), en sentido antihorario: con Z al sur, el norte (j+1) queda «arriba» en pantalla.
            geo.triangulo(a, b, d)
            geo.triangulo(a, d, c)
    return geo


def recortar(latlon, caja):
    """Parte una línea en los tramos que quedan dentro de la caja del relieve (Overpass devuelve las vías enteras)."""
    s, o, n, e = caja
    tramos, actual = [], []
    for lat, lon in latlon:
        if s <= lat <= n and o <= lon <= e:
            actual.append((lat, lon))
        elif actual:
            tramos.append(actual)
            actual = []
    if actual:
        tramos.append(actual)
    return [t for t in tramos if len(t) > 1]


def densificar(puntos, paso):
    salida = [puntos[0]]
    for a, b in zip(puntos, puntos[1:]):
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(d / paso))
        for k in range(1, n + 1):
            salida.append((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n))
    return salida


def cinta(geo: Geo, pl: Plano, puntos_xz, ancho, encima, color=None, paso=25.0):
    """Banda de `ancho` metros que sigue una línea y se apoya en el relieve."""
    pts = densificar(puntos_xz, paso)
    if len(pts) < 2:
        return
    previo = None
    for k, (x, z) in enumerate(pts):
        a = pts[max(0, k - 1)]
        b = pts[min(len(pts) - 1, k + 1)]
        dx, dz = b[0] - a[0], b[1] - a[1]
        m = math.hypot(dx, dz) or 1.0
        px, pz = -dz / m * ancho / 2, dx / m * ancho / 2
        lat, lon = pl.latlon(x, z)
        y = pl.y(lat, lon, encima)
        i1 = geo.vertice((x + px, y, z + pz), (0, 1, 0), color)
        i2 = geo.vertice((x - px, y, z - pz), (0, 1, 0), color)
        if previo:
            # sentido antihorario visto desde arriba: la cara iluminada mira al cielo
            geo.triangulo(previo[0], i2, previo[1])
            geo.triangulo(previo[0], i1, i2)
        previo = (i1, i2)


def cara(geo: Geo, esquinas, normal, color=None):
    """Cuadrilátero con la cara delantera mirando hacia `normal` (ordena los vértices si hace falta)."""
    a, b, c, d = esquinas
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - a[i] for i in range(3)]
    cruz = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    if sum(cruz[i] * normal[i] for i in range(3)) < 0:
        a, b, c, d = a, d, c, b
    i = [geo.vertice(q, normal, color) for q in (a, b, c, d)]
    geo.triangulo(i[0], i[1], i[2])
    geo.triangulo(i[0], i[2], i[3])


def muro(geo: Geo, pl: Plano, puntos_xz, alto, grosor):
    """Muro bajo que sigue una línea apoyado en el relieve (las barreras temporales de Victoria Bridge)."""
    for (x0, z0), (x1, z1) in zip(puntos_xz, puntos_xz[1:]):
        dx, dz = x1 - x0, z1 - z0
        m = math.hypot(dx, dz) or 1.0
        nx, nz = -dz / m, dx / m
        g = grosor / 2
        y0 = pl.y(*pl.latlon(x0, z0))
        y1 = pl.y(*pl.latlon(x1, z1))
        izq = [(x0 + nx * g, z0 + nz * g, y0), (x1 + nx * g, z1 + nz * g, y1)]
        der = [(x0 - nx * g, z0 - nz * g, y0), (x1 - nx * g, z1 - nz * g, y1)]
        for lado, n in ((izq, (nx, 0, nz)), (der, (-nx, 0, -nz))):
            (ax, az, ay), (bx, bz, by) = lado
            cara(geo, [(ax, ay - 2, az), (bx, by - 2, bz), (bx, by + alto, bz), (ax, ay + alto, az)], n)
        (ax, az, ay), (bx, bz, by) = izq
        (cx, cz, cy), (ex, ez, ey) = der
        cara(geo, [(ax, ay + alto, az), (bx, by + alto, bz), (ex, ey + alto, ez), (cx, cy + alto, cz)], (0, 1, 0))


def orejas(pol):
    """Triangulación por recorte de orejas de un polígono simple (lista de (x, z))."""
    n = len(pol)
    if n < 3:
        return []
    area = sum(pol[i][0] * pol[(i + 1) % n][1] - pol[(i + 1) % n][0] * pol[i][1] for i in range(n))
    idx = list(range(n)) if area > 0 else list(range(n))[::-1]
    tris, guarda = [], 0
    while len(idx) > 3 and guarda < 4 * n:
        guarda += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = pol[i0], pol[i1], pol[i2]
            if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 0:
                continue
            if any(dentro(pol[j][0], pol[j][1], [a, b, c]) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            break
    if len(idx) == 3:
        tris.append(tuple(idx))
    return tris


def edificios_malla(pl: Plano, edificios):
    geo = Geo(colores=True)
    rnd = random.Random(11)
    for ed in edificios:
        pol = [pl.xz(lat, lon) for lat, lon in ed["p"]]
        if len(pol) > 3 and pol[0] == pol[-1]:
            pol = pol[:-1]
        if len(pol) < 3:
            continue
        h = ed.get("h") or ALTURA_EDIFICIO.get(ed.get("tipo"), 7.0)
        base = min(pl.y(lat, lon) for lat, lon in ed["p"]) - 1.0
        techo = base + 1.0 + h * EXAGERACION
        tono = 0.72 + 0.1 * rnd.random()
        muro = (tono, tono * 0.985, tono * 0.95)  # caliza gris de Kendal, «the Auld Grey Town»
        tejado = (0.36 + 0.06 * rnd.random(), 0.39 + 0.05 * rnd.random(), 0.43 + 0.05 * rnd.random())  # pizarra
        cx, cz = sum(p[0] for p in pol) / len(pol), sum(p[1] for p in pol) / len(pol)
        for k in range(len(pol)):
            a, b = pol[k], pol[(k + 1) % len(pol)]
            dx, dz = b[0] - a[0], b[1] - a[1]
            m = math.hypot(dx, dz) or 1.0
            n = (dz / m, 0, -dx / m)
            if n[0] * ((a[0] + b[0]) / 2 - cx) + n[2] * ((a[1] + b[1]) / 2 - cz) < 0:
                n = (-n[0], 0, -n[2])  # normal hacia fuera del edificio
            i = [geo.vertice((a[0], base, a[1]), n, muro), geo.vertice((b[0], base, b[1]), n, muro),
                 geo.vertice((b[0], techo, b[1]), n, muro), geo.vertice((a[0], techo, a[1]), n, muro)]
            geo.triangulo(i[0], i[1], i[2])
            geo.triangulo(i[0], i[2], i[3])
        primero = len(geo.pos) // 3
        for x, z in pol:
            geo.vertice((x, techo, z), (0, 1, 0), tejado)
        for a, b, c in orejas([(x, -z) for x, z in pol]):
            geo.triangulo(primero + a, primero + b, primero + c)
    return geo


def caja(geo: Geo, centro, tam, color=None):
    """Caja con normales por cara (para casetas y pluviómetros)."""
    cx, cy, cz = centro
    sx, sy, sz = (t / 2 for t in tam)
    caras = [((1, 0, 0), (0, 0, -1), (0, 1, 0)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)), ((0, 1, 0), (1, 0, 0), (0, 0, -1)),
             ((0, -1, 0), (1, 0, 0), (0, 0, 1)), ((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (-1, 0, 0), (0, 1, 0))]
    for n, u, v in caras:
        base = len(geo.pos) // 3
        for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            p = tuple(c + s * (n[k] + a * u[k] + b * v[k]) for k, (c, s) in enumerate(zip((cx, cy, cz), (sx, sy, sz))))
            geo.vertice(p, n, color)
        geo.triangulo(base, base + 1, base + 2)
        geo.triangulo(base, base + 2, base + 3)


# ------------------------------------------------------------------ principal
def main():
    est = json.loads((AQUI / "estructura.json").read_text(encoding="utf-8"))
    o = est["origen_coordenadas"]
    elementos = {e["id"]: e for e in est["elementos"]}
    hay_geo = (GEO / "relieve.json").exists() and (GEO / "osm.json").exists()
    rel = json.loads((GEO / "relieve.json").read_text(encoding="utf-8")) if hay_geo else None
    osm = json.loads((GEO / "osm.json").read_text(encoding="utf-8")) if hay_geo else None
    t = Terreno(rel) if rel else None
    pl = Plano(o, t)

    g = Gltf()
    raiz = {"name": "KNT", "children": [], "extras": {"id": "KNT", "tipo": "activo", "nombre": elementos["KNT"]["nombre"]}}
    g.nodos.append(raiz)

    def nodo(nombre, malla, extras, **kw):
        if malla is None:
            return
        g.nodos.append({"name": nombre, "mesh": malla, "extras": extras, **kw})
        raiz["children"].append(len(g.nodos) - 1)

    agua = g.material("agua", (0.27, 0.52, 0.78, 1), rugosidad=0.25, doble=True)
    urbano = g.material("tramo_urbano", (0.27, 0.52, 0.78, 1), rugosidad=0.25, doble=True)

    if hay_geo:
        nodo("terreno", g.malla("terreno", terreno_malla(t, pl, osm["cubiertas"]),
                                g.material("terreno", (1, 1, 1, 1), rugosidad=1.0)), {"tipo": "referencia"})
        # Ríos: el tramo del Kent a menos de RADIO_URBANO_M de Victoria Bridge va en su propio nodo.
        rios = {"TRM-KENT": Geo(), "TRM-SPRINT": Geo(), "TRM-MINT": Geo(), "KNT-URB": Geo()}
        lineas_rio = [(r["nombre"], t) for r in osm["rios"] for t in recortar(r["p"], rel["caja"])]
        for nombre_rio, linea in lineas_rio:
            clave = next((k for k in ("Kent", "Sprint", "Mint") if k in nombre_rio), None)
            if not clave:
                continue
            pts = [pl.xz(lat, lon) for lat, lon in linea]
            tramos, actual, urb = [], [], None
            for p in densificar(pts, 20.0):
                u = clave == "Kent" and math.hypot(*p) < RADIO_URBANO_M
                if urb is not None and u != urb:
                    tramos.append((urb, actual + [p]))
                    actual = []
                actual.append(p)
                urb = u
            tramos.append((urb, actual))
            for u, tramo in tramos:
                if len(tramo) > 1:
                    destino = rios["KNT-URB"] if u else rios[f"TRM-{clave.upper()}"]
                    cinta(destino, pl, tramo, ANCHO_RIO[clave] * (1.25 if u else 1), 5.0 if u else 4.0)
        for clave, geo in rios.items():
            if clave == "KNT-URB":
                nodo("KNT-URB", g.malla("tramo_urbano", geo, urbano),
                     {"id": "KNT-URB", "tipo": "tramo", "rio": "River Kent", "nombre": elementos["KNT-URB"]["nombre"]})
            else:
                nodo(clave, g.malla(clave.lower(), geo, agua), {"id": clave, "tipo": "tramo", "rio": f"River {clave[4:].title()}"})
        # Barreras temporales en las dos orillas junto al punto de protección. Ocultas en el
        # glTF: el visor las enseña cuando el plan de actuación las da por preparadas o montadas.
        prt = elementos["KNT-URB-PRT"]
        cx, cz = pl.xz(prt["lat"], prt["lon"])
        barreras = Geo()
        separacion = ANCHO_RIO["Kent"] * 1.25 / 2 + 5
        for nombre_rio, linea in lineas_rio:
            if "Kent" not in nombre_rio:
                continue
            pts = densificar([pl.xz(lat, lon) for lat, lon in linea], 12.0)
            cerca = [k for k, q in enumerate(pts) if math.hypot(q[0] - cx, q[1] - cz) < RADIO_BARRERAS_M]
            if len(cerca) < 2:
                continue
            tramo = pts[cerca[0]:cerca[-1] + 1]
            for signo in (1, -1):
                orilla = []
                for k, (x, z) in enumerate(tramo):
                    a, b = tramo[max(0, k - 1)], tramo[min(len(tramo) - 1, k + 1)]
                    dx, dz = b[0] - a[0], b[1] - a[1]
                    m = math.hypot(dx, dz) or 1.0
                    orilla.append((x - dz / m * separacion * signo, z + dx / m * separacion * signo))
                muro(barreras, pl, orilla, ALTO_BARRERA, 15.0)
        nodo("KNT-URB-BAR", g.malla("barreras", barreras, g.material("barrera", (1.0, 0.80, 0.0, 1), rugosidad=0.4)),
             {"id": "KNT-URB-BAR", "tipo": "barrera", "nombre": "Barreras temporales de Victoria Bridge (supuesto del proyecto)"})
        arroyos = Geo()
        for linea in (t for a in osm["arroyos"] for t in recortar(a["p"], rel["caja"])):
            pts = [pl.xz(lat, lon) for lat, lon in linea]
            if sum(math.hypot(b[0] - c[0], b[1] - c[1]) for b, c in zip(pts, pts[1:])) > 400:
                cinta(arroyos, pl, pts, 7.0, 3.0, paso=40.0)
        nodo("arroyos", g.malla("arroyos", arroyos, g.material("arroyo", (0.40, 0.60, 0.80, 1), rugosidad=0.4, doble=True)),
             {"tipo": "referencia"})
        viales, tren = Geo(colores=True), Geo()
        for v, linea in ((v, t) for v in osm["viales"] for t in recortar(v["p"], rel["caja"])):
            pts = [pl.xz(lat, lon) for lat, lon in linea]
            if v["tipo"] == "rail":
                cinta(tren, pl, pts, ANCHO_VIAL["rail"], 2.5, paso=30.0)
            else:
                principal = v["tipo"] in ("motorway", "trunk", "primary", "secondary")
                cinta(viales, pl, pts, ANCHO_VIAL.get(v["tipo"], 6), 3.0 if principal else 2.0,
                      (0.93, 0.90, 0.82) if principal else (0.86, 0.85, 0.82), paso=30.0)
        nodo("viales", g.malla("viales", viales, g.material("vial", (1, 1, 1, 1), doble=True)), {"tipo": "referencia"})
        nodo("ferrocarril", g.malla("ferrocarril", tren, g.material("ferrocarril", (0.38, 0.34, 0.33, 1), doble=True)),
             {"tipo": "referencia"})
        # Las casas de la orilla del Kent en el centro son las que avisa el plan de actuación:
        # van en su propio nodo para que el visor pueda resaltarlas.
        kent_centro = [q for nombre_rio, linea in lineas_rio if "Kent" in nombre_rio
                       for q in densificar([pl.xz(lat, lon) for lat, lon in linea], 12.0)
                       if math.hypot(q[0] - cx, q[1] - cz) < RADIO_RIBERA_M]

        def en_ribera(ed):
            pol = [pl.xz(lat, lon) for lat, lon in ed["p"]]
            x, z = sum(q[0] for q in pol) / len(pol), sum(q[1] for q in pol) / len(pol)
            return any(math.hypot(x - a, z - b) < DISTANCIA_RIBERA_M for a, b in kent_centro)

        riberenos = [ed for ed in osm["edificios"] if ed["p"] and en_ribera(ed)]
        resto = [ed for ed in osm["edificios"] if not (ed["p"] and en_ribera(ed))]
        nodo("edificios", g.malla("edificios", edificios_malla(pl, resto),
                                  g.material("edificio", (1, 1, 1, 1), rugosidad=0.85, doble=True)), {"tipo": "referencia"})
        nodo("KNT-URB-VEC", g.malla("riberenos", edificios_malla(pl, riberenos),
                                    g.material("ribereno", (1, 1, 1, 1), rugosidad=0.85, doble=True)),
             {"id": "KNT-URB-VEC", "tipo": "riberenos", "nombre": "Edificios de las calles ribereñas del centro", "n": len(riberenos)})
    else:
        # Sin geografía descargada: maqueta esquemática con tramos rectos entre estaciones.
        aux = est["puntos_auxiliares"]
        for tramo in est["tramos"]:
            geo = Geo()
            cinta(geo, pl, [pl.xz((elementos.get(p) or aux[p])["lat"], (elementos.get(p) or aux[p])["lon"]) for p in tramo["puntos"]],
                  120.0, 5.0)
            nodo(tramo["id"], g.malla(tramo["id"].lower(), geo, agua), {"id": tramo["id"], "tipo": "tramo", "rio": tramo["rio"]})

    # Equipos en su posición de la Environment Agency: casetas, pluviómetros y punto de protección.
    mat_eq = {"EST": g.material("estacion", (0.12, 0.31, 0.47, 1), rugosidad=0.6),
              "PLU": g.material("pluviometro", (0.18, 0.55, 0.6, 1), rugosidad=0.6),
              "PRT": g.material("proteccion", (0.75, 0.2, 0.2, 1), rugosidad=0.6)}
    for e in est["elementos"]:
        if "lat" not in e:
            continue
        x, z = pl.xz(e["lat"], e["lon"])
        y = pl.y(e["lat"], e["lon"])
        geo = Geo()
        if e["id"].startswith("PLU-"):
            clase, tam = "PLU", (18, 40, 18)
        elif e["id"].startswith("EST-"):
            clase, tam = "EST", (36, 26, 30)
        else:
            clase, tam = "PRT", (110, 12, 10)
        caja(geo, (0, tam[1] / 2, 0), tam)
        g.nodos.append({"name": e["id"], "mesh": g.malla(f"caja_{e['id']}", geo, mat_eq[clase]),
                        "translation": [round(x, 1), round(y, 1), round(z, 1)],
                        "extras": {"id": e["id"], "tipo": "equipo", "nombre": e["nombre"], "padre": e["padre"],
                                   "tags": e.get("tags", [])}})
        raiz["children"].append(len(g.nodos) - 1)

    fuentes = [est["nota"]]
    if hay_geo:
        fuentes = ["Posiciones y configuración de las estaciones: Environment Agency (as-built).",
                   f"Ríos, edificios, viales y cubiertas: {osm['fuente']}, descargado el {osm['fecha']}.",
                   f"Relieve: {rel['fuente']}, malla de {rel['nx']} x {rel['ny']} puntos.",
                   f"Altura exagerada {EXAGERACION} veces. Origen en Victoria Bridge, X al este, Z al sur."]
    g.guardar(AQUI / "kent.gltf", {"version_estructura": est["version"], "fuentes": fuentes, "exageracion": EXAGERACION,
                                   "altura_origen_m": round(pl.h0, 1)}, 0)
    print(f"kent.gltf: {len(g.nodos)} nodos, {len(raiz['children'])} hijos de KNT; kent.bin: {len(g.bin) / 1e6:.1f} MB"
          + ("" if hay_geo else " (esquemática: falta maqueta/geografia)"))


if __name__ == "__main__":
    main()
