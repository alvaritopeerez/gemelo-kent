"""Descarga el histórico de 15 minutos de la Hydrology API de la Environment Agency.

La API de tiempo real (flood-monitoring) solo guarda unas cuatro semanas.
La Hydrology API guarda las series validadas («qualified») desde que se
abrió cada estación: Victoria Bridge desde 2010, con la crecida de la
tormenta Desmond (3,86 m, 5/12/2015) incluida.

Escribe un fichero por serie en datos_historicos/<wiskiID>_<magnitud>.csv.gz
con las columnas dateTime (UTC), value y quality (Good, Estimated, Suspect,
Unchecked, Missing...). Solo usa la biblioteca estándar; pide un año cada
vez y una petición a la vez, como pide la documentación de la API.

Uso: python scripts/descargar_historico.py [año_inicio]
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

BASE = "https://environment.data.gov.uk/hydrology"
SALIDA = Path(__file__).resolve().parents[1] / "datos_historicos"
SERIES = [  # (wiskiID, magnitud, nombre)
    ("730506", "nivel", "Victoria Bridge"),
    ("730120", "nivel", "Bowston"),
    ("730203", "nivel", "Sprint Mill"),
    ("730404", "nivel", "Mint Bridge"),
    ("584772", "lluvia", "Fisher Tarn"),
    ("585512", "lluvia", "Watchgate"),
    ("585160", "lluvia", "Kentmere Hallow Bank (cabecera)"),
]


def pedir(url: str, intentos: int = 4) -> bytes:
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "gemelo-kent (proyecto academico UIE)"})
            with urllib.request.urlopen(req, timeout=180) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            print(f"  reintento {i + 1} tras error: {e}", flush=True)
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"no se pudo descargar {url}")


def medida(wiski: str, magnitud: str) -> str:
    q = urllib.parse.urlencode({"station.wiskiID": wiski, "periodName": "15min"})
    datos = json.loads(pedir(f"{BASE}/id/measures.json?{q}"))
    clave = "-level-i-900-" if magnitud == "nivel" else "-rainfall-t-900-"
    ids = [m["@id"] for m in datos["items"] if clave in m["@id"]]
    if not ids:
        raise RuntimeError(f"sin serie de 15 min para {wiski}")
    return ids[0]


def descargar(wiski: str, magnitud: str, nombre: str, desde: int) -> None:
    m = medida(wiski, magnitud)
    destino = SALIDA / f"{wiski}_{magnitud}.csv.gz"
    filas = 0
    with gzip.open(destino, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["dateTime", "value", "quality"])
        for anio in range(desde, date.today().year + 1):
            q = urllib.parse.urlencode({"mineq-date": f"{anio}-01-01", "maxeq-date": f"{anio}-12-31", "_limit": 200000})
            texto = pedir(f"{m}/readings.csv?{q}").decode("utf-8")
            n = 0
            for r in csv.DictReader(io.StringIO(texto)):
                w.writerow([r["dateTime"], r["value"], r["quality"]])
                n += 1
            filas += n
            print(f"  {nombre} {anio}: {n} lecturas", flush=True)
            time.sleep(0.5)
    print(f"{nombre} ({wiski}, {magnitud}): {filas} lecturas -> {destino.name}", flush=True)


if __name__ == "__main__":
    desde = int(sys.argv[1]) if len(sys.argv) > 1 else 2010
    SALIDA.mkdir(exist_ok=True)
    for wiski, magnitud, nombre in SERIES:
        descargar(wiski, magnitud, nombre, desde)
