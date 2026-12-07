"""Conector externo con la Environment Agency (API de tiempo real, sin registro).

Es el único componente que habla con la API. El resto del gemelo recibe
los datos por el bus MQTT o los consulta en el historian (guía 3.3).

Qué hace, en cada vuelta:
  1. Pide a la API las lecturas posteriores a la última que ya tiene
     (parámetro `since`). Así, tras una caída, recupera solo lo que falta.
  2. Guarda la respuesta tal cual en el lago de datos, antes de procesarla.
  3. Asigna Q y K a cada lectura y la publica en MQTT con su marca temporal.
  4. Publica un latido para que el gemelo sepa que el conector está vivo.

Modos (variable MODO_CONECTOR):
  vivo         consulta la API real (producción)
  reproduccion vuelve a emitir las respuestas guardadas en DATOS_MUESTRA,
               con sus marcas temporales originales y acelerado FACTOR veces
               (desarrollo, ensayos y plan B si la API no responde)

Ensayos: un administrador puede publicar en kendal/GD/ENSAYO/cmd para
provocar un salto, una deriva o un corte de comunicación en un tag. Las
muestras afectadas salen con "ensayo": true para que se distingan siempre.
"""

from __future__ import annotations

import glob
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from comun import vqk  # noqa: E402
from comun.catalogo import PREFIJO, ahora_iso, mensaje, parsear_ts, tags_de_sistema, tema  # noqa: E402
from comun.infra import Parada, cliente_mqtt, enviar_alerta, latido, latido_periodico, publicar, registro  # noqa: E402

BASE = os.environ.get("EA_BASE", "https://environment.data.gov.uk/flood-monitoring")
MODO = os.environ.get("MODO_CONECTOR", "vivo")
PERIODO_SONDEO = int(os.environ.get("PERIODO_SONDEO_S", "120"))
DIAS_RELLENO = int(os.environ.get("DIAS_RELLENO", "28"))
LAGO = Path(os.environ.get("LAGO", "/lago"))
DATOS_MUESTRA = Path(os.environ.get("DATOS_MUESTRA", "/datos_muestra"))
FACTOR = float(os.environ.get("FACTOR_REPRODUCCION", "60"))
REPRODUCIR_DESDE = os.environ.get("REPRODUCIR_DESDE", "")  # ISO 8601; vacío = desde el principio
REPRODUCIR_HASTA = os.environ.get("REPRODUCIR_HASTA", "")  # ISO 8601; vacío = hasta el final de la grabación
# Modo demo: las lecturas anteriores a RAPIDO_HASTA pasan a FACTOR_RAPIDO para llenar
# la ventana de los modelos en segundos; a partir de ahí, a FACTOR (la parte que se enseña).
RAPIDO_HASTA = os.environ.get("RAPIDO_HASTA", "")
FACTOR_RAPIDO = float(os.environ.get("FACTOR_RAPIDO", "1000"))
REFRESCO_ASBUILT_S = 6 * 3600

log = registro("conector-ea")


def mensajes_previos(datos: dict) -> dict:
    """Tras un reinicio, el último valor guardado de cada tag hace de «mensaje anterior»:
    si la EA va con retraso justo al arrancar, la señal se marca obsoleta (Q=1) pero
    conserva su último valor, en vez de quedarse sin valor."""
    previos = {}
    for tag, ts in datos.get("ultimo_ts", {}).items():
        v = datos.get("ultimo_valor", {}).get(tag)
        if v is not None:
            previos[tag] = {"body": {"v": v, "k": 0, "ts": ts}}
    return previos


class Conector:
    def __init__(self):
        self.tags = tags_de_sistema("EA")
        self.estado_k = {t["tag"]: vqk.EstadoTag() for t in self.tags}
        self.fichero_estado = LAGO / "estado" / "conector_ea.json"
        self.ultimo_ts: dict[str, str] = {}
        self.fallo: dict[str, bool] = {t["tag"]: False for t in self.tags}
        self.ultimo_msg: dict[str, dict] = {}
        self.ensayos: dict[str, dict] = {}
        self.ultimo_asbuilt = 0.0
        self.sesion = requests.Session()
        self.sesion.headers["User-Agent"] = "gemelo-kent/1.0 (proyecto academico UIE)"
        self._cargar_estado()
        self.mqtt = cliente_mqtt("CONECTOR", on_message=self._orden,
                                 suscripciones=[f"{PREFIJO}/GD/ENSAYO/cmd"],
                                 will_tema=f"{PREFIJO}/GD/SALUD/conector-ea")

    # ------------------------------------------------------------ estado
    def _cargar_estado(self):
        if self.fichero_estado.exists():
            datos = json.loads(self.fichero_estado.read_text(encoding="utf-8"))
            self.ultimo_ts = datos.get("ultimo_ts", {})
            for tag, v in datos.get("ultimo_valor", {}).items():
                if tag in self.estado_k:
                    self.estado_k[tag].ultimo_valor = v
            self.ultimo_msg = mensajes_previos(datos)
            log.info("estado recuperado: %d tags con última marca temporal", len(self.ultimo_ts))

    def _guardar_estado(self):
        self.fichero_estado.parent.mkdir(parents=True, exist_ok=True)
        datos = {"ultimo_ts": self.ultimo_ts,
                 "ultimo_valor": {t: e.ultimo_valor for t, e in self.estado_k.items()}}
        tmp = self.fichero_estado.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, indent=1), encoding="utf-8")
        tmp.replace(self.fichero_estado)

    # ------------------------------------------------------------ ensayos
    def _orden(self, cl, userdata, msg):
        try:
            orden = json.loads(msg.payload)
            tag = orden["tag"]
            modo = orden["modo"]  # salto | deriva | corte | fin
        except (ValueError, KeyError):
            log.warning("orden de ensayo mal formada: %r", msg.payload[:200])
            return
        if modo == "fin":
            self.ensayos.pop(tag, None)
            log.warning("ENSAYO terminado en %s", tag)
            return
        hasta = time.time() + float(orden.get("duracion_s", 300))
        self.ensayos[tag] = {"modo": modo, "valor": float(orden.get("valor", 0.0)), "hasta": hasta,
                             "usado": False}
        log.warning("ENSAYO activado: %s en %s (%s)", modo, tag, orden)

    def _ensayo(self, tag: str):
        e = self.ensayos.get(tag)
        if e and time.time() > e["hasta"]:
            self.ensayos.pop(tag, None)
            log.warning("ENSAYO caducado en %s", tag)
            return None
        return e

    # ------------------------------------------------------------ as-built
    def refrescar_asbuilt(self):
        """Lee la ficha de cada estación (datum, escalas, estado) y la deja en
        el lago y en un tema retenido. El servicio de maqueta la compara con
        la configuración documentada y avisa si hay discrepancias."""
        if MODO != "vivo" or time.time() - self.ultimo_asbuilt < REFRESCO_ASBUILT_S:
            return
        self.ultimo_asbuilt = time.time()
        for est in sorted({t["origen"]["estacion"] for t in self.tags}):
            try:
                r = self.sesion.get(f"{BASE}/id/stations/{est}", timeout=20)
                r.raise_for_status()
                crudo = r.json()
            except (requests.RequestException, ValueError) as e:
                log.warning("no se pudo leer la ficha de la estación %s: %s", est, e)
                continue
            self._al_lago("asbuilt", est, crudo)
            item = crudo.get("items", {})
            if isinstance(item, list):
                item = item[0] if item else {}
            escala = item.get("stageScale") or {}
            if isinstance(escala, str):
                escala = {}
            resumen = {
                "estacion": est, "ts": ahora_iso(),
                "estado": str(item.get("status", "")).rsplit("/", 1)[-1],
                "datum_m": item.get("datumOffset", escala.get("datum")),
                "rango_tipico_m": [escala.get("typicalRangeLow"), escala.get("typicalRangeHigh")],
                "maximo_registro_m": (escala.get("maxOnRecord") or {}).get("value"),
            }
            publicar(self.mqtt, f"{PREFIJO}/GD/ASBUILT/{est}", resumen, retain=True)

    # ------------------------------------------------------------ lago
    def _al_lago(self, tipo: str, clave: str, crudo):
        ahora = datetime.now(timezone.utc)
        d = LAGO / "raw" / "ea" / tipo / ahora.strftime("%Y-%m-%d")
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{ahora.strftime('%H%M%S')}_{clave}.json").write_text(
            json.dumps(crudo, ensure_ascii=False), encoding="utf-8")

    # ------------------------------------------------------------ vivo
    def _since(self, tag: str) -> str:
        if tag in self.ultimo_ts:
            return self.ultimo_ts[tag]
        inicio = datetime.now(timezone.utc) - timedelta(days=DIAS_RELLENO)
        return inicio.strftime("%Y-%m-%dT%H:%M:%SZ")

    def sondear(self, definicion: dict):
        tag = definicion["tag"]
        measure = definicion["origen"]["measure"]
        ensayo = self._ensayo(tag)
        try:
            if ensayo and ensayo["modo"] == "corte":
                raise requests.ConnectionError("corte de comunicación provocado (ensayo)")
            r = self.sesion.get(f"{BASE}/id/measures/{measure}/readings",
                                params={"since": self._since(tag), "_limit": 10000}, timeout=30)
            r.raise_for_status()
            crudo = r.json()
        except (requests.RequestException, ValueError) as e:
            self._fallo_comunicacion(definicion, str(e), ensayo is not None)
            return
        self._al_lago("readings", measure, crudo)
        items = sorted(crudo.get("items", []), key=lambda it: it["dateTime"])
        if self.fallo[tag]:
            log.info("comunicación recuperada en %s; %d lecturas pendientes", tag, len(items))
            enviar_alerta("sistema", "info", f"Comunicación recuperada: {tag}",
                          f"Se recuperan {len(items)} lecturas desde {self._since(tag)}.", elemento=definicion["elemento"])
        self.fallo[tag] = False
        for n, it in enumerate(items):
            self._procesar(definicion, it.get("value"), it["dateTime"])
            if len(items) > 200 and n % 200 == 199:
                time.sleep(0.2)  # relleno: se dosifica para no saturar al historian
        self._comprobar_antiguedad(definicion)

    def _procesar(self, definicion: dict, valor, ts: str, reloj: datetime | None = None):
        tag = definicion["tag"]
        extra = {}
        ensayo = self._ensayo(tag)
        if ensayo and valor is not None:
            if ensayo["modo"] == "salto" and not ensayo["usado"]:
                valor = float(valor) + ensayo["valor"]
                ensayo["usado"] = True
                extra["ensayo"] = True
            elif ensayo["modo"] == "deriva":
                valor = float(valor) + ensayo["valor"]
                extra["ensayo"] = True
        k = vqk.coherencia(valor, definicion, self.estado_k[tag])
        # La lectura ha llegado bien por la API: su camino está sano (Q=0),
        # aunque sea antigua (relleno de históricos). La antigüedad del
        # último dato se vigila aparte, en _comprobar_antiguedad.
        q = vqk.Q_OK
        m = mensaje(tag, None if valor is None else round(float(valor), 4), q, k, ts,
                    fuente="EA", elemento=definicion["elemento"], **extra)
        publicar(self.mqtt, tema(tag), m)
        self.ultimo_msg[tag] = m
        self.ultimo_ts[tag] = ts
        if k not in (vqk.K_OK,):
            log.warning("%s v=%s K=%d (%s)", tag, valor, k, vqk.TEXTO_K.get(k))

    def _fallo_comunicacion(self, definicion: dict, error: str, es_ensayo: bool, ts: str | None = None):
        """ts: en reproducción, la hora de la grabación, para que el Q=1 caiga en la
        misma línea de tiempo que el resto de lecturas del ensayo."""
        tag = definicion["tag"]
        if not self.fallo[tag]:
            log.error("fallo de comunicación en %s: %s", tag, error)
            enviar_alerta("sistema", "aviso", f"Sin comunicación con la estación de {tag}",
                          f"La API de la Environment Agency no responde para {tag}: {error}. "
                          "El gemelo marca la señal con Q=1 y los modelos pasan a su variante reducida.",
                          elemento=definicion["elemento"], datos={"ensayo": es_ensayo})
        self.fallo[tag] = True
        previo = self.ultimo_msg.get(tag, {}).get("body", {})
        m = mensaje(tag, previo.get("v"), vqk.Q_FALLO, previo.get("k", vqk.K_NO_INIC), ts or ahora_iso(),
                    fuente="EA", elemento=definicion["elemento"], motivo="comunicacion",
                    **({"ensayo": True} if es_ensayo else {}))
        publicar(self.mqtt, tema(tag), m)

    def _comprobar_antiguedad(self, definicion: dict, reloj: datetime | None = None):
        tag = definicion["tag"]
        ts = self.ultimo_ts.get(tag)
        if not ts:
            # La estación responde pero no tiene ninguna lectura en el periodo:
            # se avisa una vez (Q=1, K=1) para que el diagnóstico lo vea.
            if self.ultimo_msg.get(tag, {}).get("body", {}).get("motivo") != "sin_datos":
                log.warning("%s no tiene lecturas en la API", tag)
                m = mensaje(tag, None, vqk.Q_FALLO, vqk.K_NO_INIC, ahora_iso(), fuente="EA",
                            elemento=definicion["elemento"], motivo="sin_datos")
                publicar(self.mqtt, tema(tag), m)
                self.ultimo_msg[tag] = m
                enviar_alerta("sistema", "aviso", f"La estación de {tag} no publica datos",
                              "La API responde, pero no hay ninguna lectura en los últimos días. "
                              "El pluviómetro se excluye de la lluvia media hasta que vuelva.", elemento=definicion["elemento"])
            return
        edad = ((reloj or datetime.now(timezone.utc)) - parsear_ts(ts)).total_seconds()
        if vqk.calidad(edad, definicion["periodo_s"], False) == vqk.Q_FALLO:
            previo = self.ultimo_msg.get(tag, {}).get("body", {})
            if previo.get("motivo") != "obsoleto":
                log.warning("%s sin datos nuevos desde %s (%.0f min)", tag, ts, edad / 60)
                m = mensaje(tag, previo.get("v"), vqk.Q_FALLO, previo.get("k", vqk.K_NO_INIC), ahora_iso(),
                            fuente="EA", elemento=definicion["elemento"], motivo="obsoleto", ultimo_dato=ts)
                publicar(self.mqtt, tema(tag), m)
                self.ultimo_msg[tag] = m

    def bucle_vivo(self, parada: Parada):
        latido_periodico(self.mqtt, PREFIJO, lambda: {"modo": MODO, "fallos": [t for t, f in self.fallo.items() if f]})
        log.info("modo vivo: %d señales, sondeo cada %d s, relleno inicial %d días",
                 len(self.tags), PERIODO_SONDEO, DIAS_RELLENO)
        while parada.activa:
            t0 = time.time()
            self.refrescar_asbuilt()
            for d in self.tags:
                if not parada.activa:
                    break
                self.sondear(d)
            self._guardar_estado()
            parada.dormir(max(5.0, PERIODO_SONDEO - (time.time() - t0)))

    # ------------------------------------------------------------ reproducción
    def bucle_reproduccion(self, parada: Parada):
        """Lee las respuestas guardadas en el lago (o en datos_muestra) y las
        reemite por orden cronológico. Cada paso de 15 min dura 900/FACTOR s."""
        lecturas = {}
        for f in glob.glob(str(DATOS_MUESTRA / "**" / "*.json"), recursive=True):
            try:
                crudo = json.loads(Path(f).read_text(encoding="utf-8"))
            except ValueError:
                continue
            for it in crudo.get("items", []) if isinstance(crudo.get("items"), list) else []:
                m = it.get("measure", "").rsplit("/", 1)[-1]
                lecturas.setdefault(m, {})[it["dateTime"]] = it.get("value")
        por_measure = {d["origen"]["measure"]: d for d in self.tags}
        eventos = sorted((ts, m, v) for m, serie in lecturas.items() if m in por_measure
                         for ts, v in serie.items()
                         if (not REPRODUCIR_DESDE or ts >= REPRODUCIR_DESDE) and (not REPRODUCIR_HASTA or ts <= REPRODUCIR_HASTA))
        if not eventos:
            log.error("no hay datos en %s para reproducir", DATOS_MUESTRA)
            while parada.activa:
                latido(self.mqtt, PREFIJO, {"modo": MODO, "aviso": "sin datos de muestra"})
                parada.dormir(30)
            return
        log.info("modo reproducción: %d lecturas de %s a %s, factor %.0f",
                 len(eventos), eventos[0][0], eventos[-1][0], FACTOR)
        reloj_previo = None
        ultimo_latido = 0.0
        for ts, measure, v in eventos:
            if not parada.activa:
                break
            reloj = parsear_ts(ts)
            if reloj_previo and reloj > reloj_previo:
                factor = FACTOR_RAPIDO if RAPIDO_HASTA and ts < RAPIDO_HASTA else FACTOR
                parada.dormir((reloj - reloj_previo).total_seconds() / factor)
            reloj_previo = reloj
            d = por_measure[measure]
            if self._ensayo(d["tag"]) and self.ensayos[d["tag"]]["modo"] == "corte":
                self._fallo_comunicacion(d, "corte de comunicación provocado (ensayo)", True, ts=ts)
                continue
            self.fallo[d["tag"]] = False
            self._procesar(d, v, ts, reloj=reloj)
            if time.time() - ultimo_latido > 10:
                latido(self.mqtt, PREFIJO, {"modo": MODO, "reloj_reproduccion": ts})
                ultimo_latido = time.time()
        log.info("reproducción terminada")
        while parada.activa:
            latido(self.mqtt, PREFIJO, {"modo": MODO, "reloj_reproduccion": "fin"})
            parada.dormir(30)


def main():
    parada = Parada()
    c = Conector()
    try:
        if MODO == "reproduccion":
            c.bucle_reproduccion(parada)
        else:
            c.bucle_vivo(parada)
    finally:
        c._guardar_estado()
        publicar(c.mqtt, f"{PREFIJO}/GD/SALUD/conector-ea",
                 {"type": "heartbeat", "servicio": "conector-ea", "estado": "parado", "ts": ahora_iso()},
                 retain=True)
        time.sleep(0.5)
        c.mqtt.loop_stop()
        log.info("conector parado")


if __name__ == "__main__":
    main()
