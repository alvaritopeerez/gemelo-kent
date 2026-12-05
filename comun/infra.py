"""Utilidades compartidas: registro, MQTT, InfluxDB y servicio de alertas.

Cada servicio importa solo lo que usa. paho-mqtt se importa dentro de la
función para que las pruebas de los módulos de cálculo no lo necesiten.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import threading
import time

import requests

SERVICIO = os.environ.get("SERVICIO", "desconocido")


def registro(nombre: str | None = None) -> logging.Logger:
    """Registro en una línea por evento, al estilo syslog, a stdout.
    Docker lo recoge y `docker compose logs` lo muestra centralizado."""
    log = logging.getLogger(nombre or SERVICIO)
    if not log.handlers:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(logging.Formatter(
            "%(asctime)s " + (nombre or SERVICIO) + " %(levelname)s %(message)s",
            "%Y-%m-%dT%H:%M:%S%z"))
        log.addHandler(h)
        log.setLevel(os.environ.get("NIVEL_LOG", "INFO"))
    return log


# --------------------------------------------------------------------- MQTT

def cliente_mqtt(usuario_env: str, on_message=None, suscripciones=(), will_tema=None):
    import paho.mqtt.client as mqtt

    log = registro()
    host = os.environ.get("MQTT_HOST", "mosquitto")
    port = int(os.environ.get("MQTT_PORT", "1883"))
    usuario = os.environ.get(f"MQTT_USER_{usuario_env}")
    clave = os.environ.get(f"MQTT_PASS_{usuario_env}")

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{SERVICIO}-{os.getpid()}")
    if usuario:
        c.username_pw_set(usuario, clave)
    if will_tema:
        c.will_set(will_tema, json.dumps({"type": "heartbeat", "estado": "caido", "servicio": SERVICIO}),
                   qos=1, retain=True)
    c.reconnect_delay_set(min_delay=1, max_delay=30)

    def _conectado(cl, userdata, flags, rc, properties=None):
        if rc == 0:
            log.info("conectado al broker %s:%s como %s", host, port, usuario)
            for s in suscripciones:
                cl.subscribe(s, qos=1)
        else:
            log.error("el broker rechazó la conexión: %s", rc)

    def _desconectado(cl, userdata, flags, rc, properties=None):
        log.warning("desconectado del broker (%s); se reintentará", rc)

    c.on_connect = _conectado
    c.on_disconnect = _desconectado
    if on_message:
        c.on_message = on_message

    while True:
        try:
            c.connect(host, port, keepalive=30)
            break
        except OSError as e:
            log.warning("broker no disponible (%s); reintento en 3 s", e)
            time.sleep(3)
    c.loop_start()
    return c


def publicar(c, tema: str, carga: dict, retain: bool = False, qos: int = 1):
    c.publish(tema, json.dumps(carga, ensure_ascii=False), qos=qos, retain=retain)


def latido(c, prefijo: str, extra: dict | None = None):
    from comun.catalogo import ahora_iso
    carga = {"type": "heartbeat", "servicio": SERVICIO, "estado": "vivo", "ts": ahora_iso()}
    if extra:
        carga.update(extra)
    publicar(c, f"{prefijo}/GD/SALUD/{SERVICIO}", carga, retain=True)


def latido_periodico(c, prefijo: str, extra=None, cada: float = 15.0):
    """Latido en un hilo propio, independiente de lo que tarde el trabajo
    principal (un sondeo lento no debe parecer un servicio caído)."""
    def bucle():
        while True:
            try:
                latido(c, prefijo, extra() if callable(extra) else extra)
            except Exception as e:  # noqa: BLE001
                registro().warning("no se pudo publicar el latido: %s", e)
            time.sleep(cada)
    threading.Thread(target=bucle, daemon=True).start()


# ----------------------------------------------------------------- InfluxDB

class Influx:
    """Cliente mínimo de InfluxDB 1.x por HTTP (escritura en line protocol y
    consultas InfluxQL). Evita una dependencia más en la imagen."""

    def __init__(self):
        self.url = os.environ.get("INFLUX_URL", "http://influxdb:8086")
        self.db = os.environ.get("INFLUX_DB", "kent")
        self.auth = (os.environ.get("INFLUX_USER", ""), os.environ.get("INFLUX_PASS", ""))
        if not self.auth[0]:
            self.auth = None

    def escribir(self, lineas: list[str]):
        if not lineas:
            return
        r = requests.post(f"{self.url}/write", params={"db": self.db, "precision": "ms"},
                          data="\n".join(lineas).encode("utf-8"), auth=self.auth, timeout=15)
        r.raise_for_status()

    def consultar(self, q: str) -> list[dict]:
        r = requests.get(f"{self.url}/query", params={"db": self.db, "q": q, "epoch": "ms"},
                         auth=self.auth, timeout=30)
        r.raise_for_status()
        filas = []
        for res in r.json().get("results", []):
            for serie in res.get("series", []) or []:
                cols = serie["columns"]
                etiquetas = serie.get("tags", {})
                for valores in serie["values"]:
                    fila = dict(zip(cols, valores))
                    fila.update(etiquetas)
                    filas.append(fila)
        return filas


def esperar_influx(influx: Influx, log, intentos: int = 60):
    for _ in range(intentos):
        try:
            requests.get(f"{influx.url}/ping", timeout=3).raise_for_status()
            return
        except requests.RequestException:
            log.info("esperando a InfluxDB...")
            time.sleep(2)
    raise RuntimeError("InfluxDB no responde")


# ------------------------------------------------------------------ Alertas

def enviar_alerta(categoria: str, gravedad: str, titulo: str, detalle: str,
                  origen: str | None = None, elemento: str | None = None, datos: dict | None = None):
    """Envía una alerta al servicio central de notificaciones (guía 4.8).
    Si el servicio no responde, la alerta se registra y no se pierde el hilo."""
    url = os.environ.get("ALERTAS_URL", "http://servicios:8000/api/alertas")
    token = os.environ.get("TOKEN_INTERNO", "")
    carga = {"categoria": categoria, "gravedad": gravedad, "titulo": titulo, "detalle": detalle,
             "origen": origen or SERVICIO, "elemento": elemento, "datos": datos or {}}
    try:
        requests.post(url, json=carga, headers={"X-Token-Interno": token}, timeout=5).raise_for_status()
    except requests.RequestException as e:
        registro().warning("no se pudo entregar la alerta '%s': %s", titulo, e)


# ------------------------------------------------------------ Parada limpia

class Parada:
    """Atiende SIGTERM/SIGINT para cerrar de forma controlada."""

    def __init__(self):
        self.evento = threading.Event()
        signal.signal(signal.SIGTERM, self._parar)
        signal.signal(signal.SIGINT, self._parar)

    def _parar(self, *_):
        registro().info("señal de parada recibida; cerrando de forma ordenada")
        self.evento.set()

    @property
    def activa(self) -> bool:
        return not self.evento.is_set()

    def dormir(self, s: float):
        self.evento.wait(s)
