"""Historian: escucha el bus y guarda cada muestra en InfluxDB.

Es el único que escribe series temporales. Guarda V, Q y K juntos para que
nadie consulte un valor sin saber si es fiable, y marca las muestras de
ensayo para poder filtrarlas.
"""

from __future__ import annotations

import json
import queue
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from comun.catalogo import PREFIJO, parsear_ts, tag_de_tema  # noqa: E402
from comun.infra import Influx, Parada, cliente_mqtt, esperar_influx, latido, registro  # noqa: E402

log = registro("historian")
cola: "queue.Queue[str]" = queue.Queue()


def escapar(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def a_linea(cuerpo: dict) -> str | None:
    """Convierte un mensaje de tag en una línea de InfluxDB (line protocol)."""
    tag = cuerpo.get("t")
    ts = cuerpo.get("ts")
    if not tag or not ts:
        return None
    ms = int(parsear_ts(ts).timestamp() * 1000)
    v = cuerpo.get("v")
    campos = [f"q={int(cuerpo.get('q', 1))}i", f"k={int(cuerpo.get('k', 1))}i"]
    if isinstance(v, bool):
        campos.append(f"v={1 if v else 0}")
    elif isinstance(v, (int, float)):
        campos.append(f"v={float(v)}")
    elif isinstance(v, str):
        campos.append(f's="{escapar(v)}"')
    ensayo = "true" if cuerpo.get("ensayo") else "false"
    fuente = cuerpo.get("fuente", "GD")
    etiquetas = f"tag={tag.replace(' ', '_')},fuente={fuente},ensayo={ensayo}"
    return f"senal,{etiquetas} {','.join(campos)} {ms}"


def linea_prevision(cuerpo: dict) -> str | None:
    """Las previsiones se guardan también en el instante al que se refieren
    (campo `objetivo`), para poder dibujar en la misma escala de tiempo lo
    que se previó y lo que después se midió."""
    obj = cuerpo.get("objetivo")
    if not obj or not isinstance(cuerpo.get("v"), (int, float)):
        return None
    ms = int(parsear_ts(obj.replace(" ", "T")).timestamp() * 1000)
    hor = "1h" if cuerpo["t"].endswith("1h") else "2h"
    lo, hi = (cuerpo.get("intervalo90") or [cuerpo["v"], cuerpo["v"]])
    return (f"prevision,tag={cuerpo['t']},horizonte={hor},variante={cuerpo.get('variante', '-')} "
            f"v={float(cuerpo['v'])},lo90={float(lo)},hi90={float(hi)} {ms}")


def al_mensaje(cl, userdata, msg):
    try:
        carga = json.loads(msg.payload)
    except ValueError:
        return
    if carga.get("type") == "tag":
        linea = a_linea(carga["body"])
        if linea:
            cola.put(linea)
        extra = linea_prevision(carga["body"])
        if extra:
            cola.put(extra)
    elif carga.get("type") == "heartbeat":
        servicio = carga.get("servicio", tag_de_tema(msg.topic))
        vivo = 1 if carga.get("estado") == "vivo" else 0
        cola.put(f"salud,servicio={servicio} vivo={vivo}i {int(time.time() * 1000)}")


def main():
    parada = Parada()
    influx = Influx()
    esperar_influx(influx, log)
    c = cliente_mqtt("HISTORIAN", on_message=al_mensaje, suscripciones=[f"{PREFIJO}/#"],
                     will_tema=f"{PREFIJO}/GD/SALUD/historian")
    escritas = 0
    ultimo_latido = 0.0
    while parada.activa:
        lote = []
        try:
            while len(lote) < 5000:
                lote.append(cola.get(timeout=1 if not lote else 0.05))
        except queue.Empty:
            pass
        if lote:
            try:
                influx.escribir(lote)
                escritas += len(lote)
            except Exception as e:  # noqa: BLE001
                log.error("no se pudo escribir en InfluxDB (%s); se reintenta el lote", e)
                for linea in lote:
                    cola.put(linea)
                parada.dormir(2)
        if time.time() - ultimo_latido > 15:
            latido(c, PREFIJO, {"muestras_escritas": escritas, "pendientes": cola.qsize()})
            ultimo_latido = time.time()
    c.loop_stop()
    log.info("historian parado; %d muestras escritas en esta sesión", escritas)


if __name__ == "__main__":
    main()
