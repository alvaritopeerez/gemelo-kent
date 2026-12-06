"""Comprobaciones estáticas de los scripts de operación y la configuración.

Cubren fallos que la prueba de despliegue no ve porque en GitHub Actions
el gemelo se arranca en Linux: el script de Windows (gemelo.ps1) tiene que
ofrecer las mismas órdenes que el de Linux y no puede redirigir el stderr
de docker (en Windows PowerShell, con ErrorActionPreference = Stop, eso
convierte un aviso de docker en un error que corta el script). Además, el
ensayo no puede compartir puertos con producción y su tablero de Grafana
tiene que mirar al día que se reproduce.

Uso: python scripts/verificar_scripts.py   (código de salida = número de fallos)
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
FALLOS = []


def comprobar(nombre, ok, evidencia=""):
    print(f"[{'OK' if ok else 'FALLO'}] {nombre}" + (f" · {evidencia}" if evidencia else ""))
    if not ok:
        FALLOS.append(nombre)


def leer(nombre):
    return (RAIZ / nombre).read_text(encoding="utf-8-sig")


def env(nombre):
    return dict(l.split("=", 1) for l in leer(nombre).splitlines() if "=" in l and not l.startswith("#"))


ps1, sh = leer("gemelo.ps1"), leer("gemelo.sh")
ordenes_ps1 = set(re.findall(r'^\s{2}"([a-z-]+)"\s*\{', ps1, re.M))
ordenes_sh = set(re.findall(r"^\s{2}([a-z-]+)\)", sh, re.M))
comprobar("gemelo.ps1 y gemelo.sh tienen las mismas órdenes", ordenes_ps1 == ordenes_sh,
          f"solo en ps1: {sorted(ordenes_ps1 - ordenes_sh)}; solo en sh: {sorted(ordenes_sh - ordenes_ps1)}"
          if ordenes_ps1 != ordenes_sh else ", ".join(sorted(ordenes_ps1)))

redirigidas = [l.strip() for l in ps1.splitlines()
               if re.search(r"\bdocker\b", l) and re.search(r"\s(2|\*)>(\$null|&1|\s*\S)", l) and not l.lstrip().startswith("#")]
comprobar("gemelo.ps1 no redirige el stderr de docker", not redirigidas, "; ".join(redirigidas))

prod, dev = env(".env.example"), env(".env.dev.example")
puertos = sorted(k for k in prod if k.startswith("PUERTO_"))
choques = [k for k in puertos if prod[k] == dev.get(k)]
comprobar("el ensayo no comparte puertos con producción", bool(puertos) and not choques and all(k in dev for k in puertos),
          ", ".join(f"{k}: {prod[k]} / {dev.get(k)}" for k in puertos))

dev_yml = leer("docker-compose.dev.yml")
desde = re.search(r"REPRODUCIR_DESDE:\s*\$\{REPRODUCIR_DESDE:-([^}]+)\}", dev_yml).group(1)
hasta = re.search(r"REPRODUCIR_HASTA:\s*\$\{REPRODUCIR_HASTA:-([^}]+)\}", dev_yml).group(1)
tablero = json.loads(leer("grafana/dashboards_ensayo/kent.json"))
t = tablero["time"]
# Si la reproducción siguiera después del final del tablero, Grafana se quedaría en un estado y la interfaz en otro.
comprobar("el tablero del ensayo cubre toda la reproducción",
          not t["from"].startswith("now") and t["from"][:16] <= desde[:16] and hasta[:16] <= t["to"][:16],
          f"tablero {t['from']} a {t['to']}; reproducción {desde} a {hasta}")
salud = [p for p in tablero["panels"] if "Salud" in p["title"]]
comprobar("la salud del ensayo se consulta en tiempo real (no con el rango del tablero)",
          bool(salud) and all("now()" in t["query"] and "$timeFilter" not in t["query"] for p in salud for t in p["targets"]))

html = leer("servicios/web/index.html")
rutas = re.findall(r'"(/web/vendor/[^"]+)"', html)
faltan = [r for r in rutas if not (RAIZ / "servicios" / r.removeprefix("/")).exists()]
comprobar("las bibliotecas del visor 3D están en el repositorio (no dependen de Internet)",
          bool(rutas) and not faltan and "cdn." not in html, ", ".join(faltan) or ", ".join(rutas))
gltf = json.loads(leer("maqueta/kent.gltf"))
bins = [b["uri"] for b in gltf["buffers"] if not b["uri"].startswith("data:")]
comprobar("la maqueta glTF tiene su fichero binario", all((RAIZ / "maqueta" / b).exists() for b in bins), ", ".join(bins))

print(f"\n{len(FALLOS)} fallos")
sys.exit(len(FALLOS))
