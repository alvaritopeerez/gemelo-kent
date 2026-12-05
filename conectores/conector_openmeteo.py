"""Conector externo con Open-Meteo (previsión de precipitación, sin registro).

Segundo sistema externo, segundo conector: cada sistema tiene el suyo
(guía 4.4 y 6.1). Publica la lluvia prevista en la próxima hora y en las
tres próximas en el centro de la cuenca. Es un dato de previsión, no una
medida: el gemelo lo usa para matizar la recomendación, nunca para validar.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from comun import vqk  # noqa: E402
from comun.catalogo import PREFIJO, ahora_iso, mensaje, tags_de_sistema, tema  # noqa: E402
from comun.infra import Parada, cliente_mqtt, enviar_alerta, latido, latido_periodico, publicar, registro  # noqa: E402

URL = os.environ.get("OPENMETEO_URL", "https://api.open-meteo.com/v1/forecast")
PERIODO = int(os.environ.get("PERIODO_OPENMETEO_S", "1800"))
LAGO = Path(os.environ.get("LAGO", "/lago"))
MODO = os.environ.get("MODO_CONECTOR", "vivo")

log = registro("conector-openmeteo")


def sumar_proximas(horas: list[str], valores: list[float], n: int, ahora: datetime) -> float | None:
    """Suma la precipitación de las n horas siguientes a `ahora`."""
    futuras = [v for h, v in zip(horas, valores)
               if datetime.fromisoformat(h).replace(tzinfo=timezone.utc) >= ahora.replace(minute=0, second=0, microsecond=0)]
    futuras = [v for v in futuras[:n] if v is not None]
    return round(sum(futuras), 2) if len(futuras) == n else None


def main():
    parada = Parada()
    tags = {t["tag"]: t for t in tags_de_sistema("OPENMETEO")}
    t1 = tags["KNT_CUE.rainfall_fcst_1h"]
    t3 = tags["KNT_CUE.rainfall_fcst_3h"]
    estados = {k: vqk.EstadoTag() for k in tags}
    c = cliente_mqtt("CONECTOR", will_tema=f"{PREFIJO}/GD/SALUD/conector-openmeteo")
    fallo = False
    latido_periodico(c, PREFIJO, lambda: {"modo": MODO, "fallo": fallo})
    while parada.activa:
        if MODO == "reproduccion":
            # En reproducción no hay previsión histórica: se publica Q=1 para
            # que la recomendación lo sepa y no la use.
            for d in (t1, t3):
                publicar(c, tema(d["tag"]), mensaje(d["tag"], None, vqk.Q_FALLO, vqk.K_NO_INIC, ahora_iso(),
                                                     fuente="OPENMETEO", motivo="sin prevision en reproduccion"))
            latido(c, PREFIJO, {"modo": MODO})
            parada.dormir(PERIODO)
            continue
        try:
            r = requests.get(URL, params={"latitude": t1["origen"]["lat"], "longitude": t1["origen"]["lon"],
                                          "hourly": "precipitation", "forecast_days": 2, "timezone": "UTC"},
                             timeout=20)
            r.raise_for_status()
            crudo = r.json()
            ahora = datetime.now(timezone.utc)
            d = LAGO / "raw" / "openmeteo" / ahora.strftime("%Y-%m-%d")
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{ahora.strftime('%H%M%S')}_forecast.json").write_text(json.dumps(crudo), encoding="utf-8")
            horas = crudo["hourly"]["time"]
            valores = crudo["hourly"]["precipitation"]
            for defin, n in ((t1, 1), (t3, 3)):
                v = sumar_proximas(horas, valores, n, ahora)
                k = vqk.coherencia(v, defin, estados[defin["tag"]])
                # Retenido: quien se conecte después (por ejemplo, tras reiniciar
                # el servicio de modelos) recibe la última previsión al momento.
                publicar(c, tema(defin["tag"]), mensaje(defin["tag"], v, vqk.Q_OK, k, ahora_iso(),
                                                         fuente="OPENMETEO", elemento=defin["elemento"]), retain=True)
            if fallo:
                log.info("previsión recuperada")
            fallo = False
        except (requests.RequestException, KeyError, ValueError) as e:
            if not fallo:
                log.error("Open-Meteo no responde: %s", e)
                enviar_alerta("sistema", "aviso", "Sin previsión de lluvia",
                              f"Open-Meteo no responde ({e}). La recomendación se calcula solo con datos medidos.")
            fallo = True
            for defin in (t1, t3):
                publicar(c, tema(defin["tag"]), mensaje(defin["tag"], None, vqk.Q_FALLO, vqk.K_NO_INIC, ahora_iso(),
                                                         fuente="OPENMETEO", motivo="comunicacion"))
        parada.dormir(PERIODO)
    publicar(c, f"{PREFIJO}/GD/SALUD/conector-openmeteo",
             {"type": "heartbeat", "servicio": "conector-openmeteo", "estado": "parado", "ts": ahora_iso()}, retain=True)
    c.loop_stop()


if __name__ == "__main__":
    main()
