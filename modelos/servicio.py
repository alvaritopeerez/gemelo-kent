"""Servicio de modelos: ejecuta MOD-002, MOD-003 y MOD-004 en tiempo casi real
y expone todos los modelos por una API (entradas, salidas, parámetros), que
es el papel que la guía da a una FMU cuando el modelo está en Python (4.7.5).

Ciclo: cuando llega una lectura nueva de Victoria Bridge, toma las últimas
8 horas del historian, prevé, decide, diagnostica y publica en el bus. Los
modelos corren aquí, en el backend; la interfaz solo muestra resultados.
"""

from __future__ import annotations

import glob
import json
import os
import sys
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from pydantic import BaseModel

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from comun import vqk  # noqa: E402
from comun.catalogo import PREFIJO, ahora_iso, catalogo, mensaje, parsear_ts, tag_de_tema, tema  # noqa: E402
from comun.infra import Influx, Parada, cliente_mqtt, enviar_alerta, esperar_influx, latido, publicar, registro  # noqa: E402
from modelos import nucleo as N  # noqa: E402
from modelos.diagnostico import diagnosticar  # noqa: E402

log = registro("modelos")
REPO = RAIZ / "modelos" / "repositorio"
VENTANA = timedelta(hours=8)
MODO = os.environ.get("MODO_CONECTOR", "vivo")


def rfc(t) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def cargar_ultima(id_modelo: str) -> dict | None:
    """Carga la versión más reciente del repositorio de modelos."""
    fich = sorted(glob.glob(str(REPO / f"{id_modelo}_v*.json")),
                  key=lambda f: [int(x) if x.isdigit() else x for x in Path(f).stem.split("_v")[1].replace("-", ".").split(".")])
    if not fich:
        return None
    d = json.loads(Path(fich[-1]).read_text(encoding="utf-8"))
    d["_fichero"] = Path(fich[-1]).name
    return d


class Motor:
    def __init__(self):
        self.influx = Influx()
        self.ultimos: dict[str, dict] = {}
        self.ultimo_vb_ts: str | None = None
        self.previsiones_1h: dict[pd.Timestamp, float] = {}
        self.residuos_1h: list[float] = []
        self.estado_publicado: int | None = None
        self.racha_bajada = 0
        self.diag_activos: dict[str, dict] = {}
        self.resultado: dict = {}
        self.recargar()

    def recargar(self):
        self.mod002 = cargar_ultima("MOD-002")
        self.mod001 = cargar_ultima("MOD-001")
        self.arx = {}
        if self.mod002:
            for var, porh in self.mod002["variantes"].items():
                for h, d in porh.items():
                    self.arx[(var, int(h))] = N.ARX.de_dict(d)
            log.info("MOD-002 %s cargado (%s)", self.mod002["version"], self.mod002["_fichero"])
        else:
            log.warning("MOD-002 sin calibrar: solo se ejecutará el diagnóstico")
        if self.mod001:
            log.info("MOD-001 %s cargado: %s", self.mod001["version"], self.mod001["parametros"]["ecuacion"])

    # ------------------------------------------------------------ bus
    def al_mensaje(self, cl, userdata, msg):
        try:
            carga = json.loads(msg.payload)
        except ValueError:
            return
        if carga.get("type") != "tag":
            return
        b = carga["body"]
        tag = b.get("t") or tag_de_tema(msg.topic)
        if tag.startswith("GD."):
            return
        self.ultimos[tag] = b
        if tag == "KENT_VB.level" and b.get("q") == 0:
            # En vivo, las lecturas de más de 2 h son relleno histórico: no se
            # prevé sobre ellas (serían «previsiones» del pasado). En
            # reproducción, todas las lecturas son antiguas a propósito.
            if MODO == "vivo" and (pd.Timestamp.now(tz="UTC") - pd.Timestamp(b["ts"])) > timedelta(hours=2):
                return
            self.ultimo_vb_ts = b["ts"]

    # ------------------------------------------------------------ datos
    def sembrar_desde_historian(self):
        """Al arrancar, toma del historian el último mensaje de cada señal para
        no esperar a la siguiente lectura (hasta 15 min) antes del primer ciclo."""
        try:
            # Con varios selectores (last de v, q y k) InfluxQL devuelve como hora
            # el inicio del rango; por eso se pide la última fila completa.
            filas = self.influx.consultar("SELECT v, q, k FROM senal WHERE fuente='EA' AND time > now() - 2d "
                                          "GROUP BY \"tag\" ORDER BY time DESC LIMIT 1")
        except Exception as e:  # noqa: BLE001
            log.warning("no se pudo sembrar el estado desde el historian: %s", e)
            return
        from datetime import datetime, timezone
        for f in filas:
            ts = datetime.fromtimestamp(f["time"] / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.ultimos.setdefault(f["tag"], {"t": f["tag"], "v": f["v"], "q": int(f["q"]), "k": int(f["k"]), "ts": ts,
                                                "elemento": catalogo().get(f["tag"], {}).get("elemento")})
        vb = self.ultimos.get("KENT_VB.level")
        if vb and vb["q"] == 0 and not self.ultimo_vb_ts:
            self.ultimo_vb_ts = vb["ts"]
            log.info("estado sembrado desde el historian; última lectura de Victoria Bridge %s", vb["ts"])

    def ventana(self, fin: str) -> pd.DataFrame:
        t_fin = parsear_ts(fin)
        t_ini = t_fin - VENTANA
        filas = self.influx.consultar(
            f"SELECT v, q, k FROM senal WHERE fuente='EA' AND time > '{rfc(t_ini)}' "
            f"AND time <= '{rfc(t_fin)}' GROUP BY \"tag\"")
        df = pd.DataFrame(filas)
        if df.empty:
            return N.rejilla(df)
        df["time"] = pd.to_datetime(df["time"], unit="ms", utc=True)
        df = df[[vqk.es_utilizable(int(q), int(k)) for q, k in zip(df["q"], df["k"])]]
        df["v"] = pd.to_numeric(df["v"], errors="coerce")
        g = N.rejilla(df.dropna(subset=["v"]))
        g = g.reindex(pd.date_range(end=pd.Timestamp(t_fin).floor("15min"), periods=33, freq="15min"))
        # Cada estación publica a su ritmo y con retraso distinto: en tiempo real
        # se usa el último valor conocido de cada nivel durante 30 min como máximo.
        for c in N.COLUMNAS_NIVEL:
            g[c] = g[c].ffill(limit=2)
        return g

    def _utilizable_ahora(self, tag: str) -> bool:
        m = self.ultimos.get(tag)
        return bool(m) and vqk.es_utilizable(int(m.get("q", 1)), int(m.get("k", 1)))

    # ------------------------------------------------------------ ciclo
    def ciclo(self, mqtt):
        ts = self.ultimo_vb_ts
        # Se recalcula con cada lectura nueva de Victoria Bridge y también
        # cuando cambia la calidad de alguna señal (por ejemplo, se corta una
        # estación): así la variante del modelo y el diagnóstico reaccionan
        # sin esperar a la siguiente lectura.
        firma = (ts, tuple(sorted((t, m.get("q"), m.get("k")) for t, m in self.ultimos.items())))
        if not ts or firma == getattr(self, "_firma", None):
            return
        self._firma = firma
        df = self.ventana(ts)
        if df.empty or df["VB"].isna().all():
            self.resultado = {"ts": ts, "aviso": "sin datos utilizables de Victoria Bridge en la ventana"}
            return
        t = df.index[-1]
        obs = df["VB"].iloc[-1]
        res = {"ts": ts, "obs": None if pd.isna(obs) else float(obs)}

        # residuo de la previsión a 1 h que se hizo hace una hora (estimación por diferencia)
        if t in self.previsiones_1h and not pd.isna(obs):
            self.residuos_1h.append(self.previsiones_1h.pop(t) - float(obs))
            self.residuos_1h = self.residuos_1h[-12:]
        self.previsiones_1h = {k: v for k, v in self.previsiones_1h.items() if k > t - timedelta(hours=3)}

        extra = []
        if self.arx and not pd.isna(obs):
            entradas = self.mod002["entradas_aguas_arriba"]
            completo = ("completo", 4) in self.arx and all(
                self._utilizable_ahora(N.COLUMNAS_NIVEL[u]) and df[u].iloc[[-1, -2, -5]].notna().all() for u in entradas)
            var = "completo" if completo else "reducido"
            X = N.matriz_arx(df, self.arx[(var, 4)].aguas_arriba).iloc[[-1]].fillna({"P_1h": 0, "P_3h": 0, "P_6h": 0})
            if var == "completo" and X[self.arx[(var, 4)].variables].isna().any(axis=1).iloc[0]:
                var = "reducido"
                X = N.matriz_arx(df, []).iloc[[-1]].fillna({"P_1h": 0, "P_3h": 0, "P_6h": 0})
            if not X[self.arx[(var, 4)].variables].isna().any(axis=1).iloc[0]:
                m1, m2 = self.arx[(var, 4)], self.arx[(var, 8)]
                p1, p2 = float(m1.predecir(X)[0]), float(m2.predecir(X)[0])
                self.previsiones_1h[t + timedelta(hours=1)] = p1
                lo, hi = self.mod002["rango_validado_m"]
                if obs > hi + 0.10 or p2 > hi + 0.10:
                    rango = f"{lo:.2f} a {hi:.2f}".replace(".", ",")
                    extra.append(f"Atención: el nivel sale del rango validado del modelo ({rango} m); "
                                 "la previsión es una extrapolación.")
                    self._alerta_unica("extrapolacion", "modelo", "aviso", "MOD-002 fuera de su rango validado",
                                       f"Nivel {obs:.2f} m, previsto {p2:.2f} m; rango validado {lo:.2f}-{hi:.2f} m.")
                if var == "reducido":
                    extra.append("Falta alguna estación aguas arriba: se usa la variante reducida, menos precisa en subida.")
                ensayo = any(self.ultimos.get(tg, {}).get("ensayo") for tg in N.COLUMNAS_NIVEL.values())
                if ensayo:
                    extra.append("ENSAYO en curso: hay datos alterados a propósito para la demostración.")
                fc = self.ultimos.get("KNT_CUE.rainfall_fcst_3h", {})
                lluvia_prev = fc.get("v") if fc.get("q") == 0 else None
                subida = float(df["VB"].iloc[-1] - df["VB"].iloc[-5]) if not pd.isna(df["VB"].iloc[-5]) else 0.0
                s1, s2 = m1.sigma_en(float(obs)), m2.sigma_en(float(obs))
                dec = N.decidir(float(obs), subida, p1, p2, s1, s2, lluvia_prev, var, extra)
                estado, self.racha_bajada = N.confirmar_bajada(self.estado_publicado, dec["estado"], self.racha_bajada)
                if estado != dec["estado"]:
                    extra = extra + [f"Se mantiene {N.ESTADOS[estado]} aunque los datos ya apuntan a {dec['estado_texto']}: "
                                     f"la bajada se confirma tras {N.CICLOS_CONFIRMAR_BAJADA} lecturas seguidas "
                                     f"(van {self.racha_bajada})."]
                    dec = N.decidir(float(obs), subida, p1, p2, s1, s2, lluvia_prev, var, extra,
                                    estado_minimo=estado)
                self._cambio_variante = var != getattr(self, "_variante_previa", var)
                self._variante_previa = var
                res.update({"pred_1h": p1, "pred_2h": p2, "sigma_1h": s1, "sigma_2h": s2,
                            "variante": var, **dec})
                comunes = {"fuente": "GD", "modelo": "MOD-002", "version": self.mod002["version"], "variante": var}
                publicar(mqtt, tema("GD.KENT_VB.level_pred_1h"), mensaje(
                    "GD.KENT_VB.level_pred_1h", round(p1, 3), 0, 0, ts, objetivo=str(t + timedelta(hours=1)),
                    intervalo90=[round(p1 - 1.645 * s1, 3), round(p1 + 1.645 * s1, 3)], **comunes))
                publicar(mqtt, tema("GD.KENT_VB.level_pred_2h"), mensaje(
                    "GD.KENT_VB.level_pred_2h", round(p2, 3), 0, 0, ts, objetivo=str(t + timedelta(hours=2)),
                    intervalo90=[round(p2 - 1.645 * s2, 3), round(p2 + 1.645 * s2, 3)], **comunes))
                publicar(mqtt, tema("GD.KENT_VB.p_aviso_2h"), mensaje(
                    "GD.KENT_VB.p_aviso_2h", round(dec["p_aviso_2h"], 3), 0, 0, ts, fuente="GD", modelo="MOD-003"))
                publicar(mqtt, tema("GD.KENT.state"), mensaje(
                    "GD.KENT.state", dec["estado"], 0, 0, ts, fuente="GD", modelo="MOD-003", texto=dec["estado_texto"]), retain=True)
                self._recomendar(mqtt, ts, dec)

        if "pred_1h" not in res:
            faltan = [c for c in N.COLUMNAS_NIVEL if df[c].iloc[[-1, -2, -5, -9]].isna().any()]
            res["aviso"] = f"sin previsión: faltan datos recientes de {', '.join(faltan) or 'lluvia'}"
            log.warning(res["aviso"])

        # ---- diagnóstico
        cambio = {tag: float(df[c].iloc[-1] - df[c].iloc[-5])
                  for c, tag in N.COLUMNAS_NIVEL.items() if not pd.isna(df[c].iloc[-1]) and not pd.isna(df[c].iloc[-5])}
        lluvia = self._lluvia_3h_por_pluviometro(ts)
        hallazgos = diagnosticar({"ultimos": self.ultimos, "cambio_1h": cambio, "lluvia_3h": lluvia,
                                  "residuos_1h": self.residuos_1h,
                                  "sigma_1h": self.arx[("completo", 4)].sigma if ("completo", 4) in self.arx
                                  else (self.arx[("reducido", 4)].sigma if self.arx else None)})
        self._publicar_diagnostico(hallazgos)
        res["diagnostico"] = hallazgos
        self.resultado = res

    def _lluvia_3h_por_pluviometro(self, fin: str) -> dict:
        t_fin = parsear_ts(fin)
        filas = self.influx.consultar(
            "SELECT sum(v) FROM senal WHERE fuente='EA' AND \"tag\"=~/rainfall/ AND q=0 "
            f"AND time > '{rfc(t_fin - timedelta(hours=3))}' AND time <= '{rfc(t_fin)}' GROUP BY \"tag\"")
        return {f["tag"]: f["sum"] for f in filas}

    def _recomendar(self, mqtt, ts: str, dec: dict):
        """La recomendación vigente se actualiza en cada ciclo (fundamentos al
        día) con el mismo identificador mientras no cambie el estado; un
        cambio de estado o de variante abre una recomendación nueva y avisa."""
        nueva = dec["estado"] != self.estado_publicado or self._cambio_variante
        anterior = self.estado_publicado
        if nueva:
            self.rec_id = str(uuid.uuid4())[:8]
        self.estado_publicado = dec["estado"]
        publicar(mqtt, tema("GD.KENT.recommendation"), mensaje(
            "GD.KENT.recommendation", dec["recomendacion"], 0, 0, ts, fuente="GD", modelo="MOD-003", id=self.rec_id,
            estado=dec["estado"], estado_texto=dec["estado_texto"], fundamentos=dec["fundamentos"],
            p_aviso_2h=round(dec["p_aviso_2h"], 3), minutos_hasta_umbral=dec["minutos_hasta_umbral"]), retain=True)
        if not nueva:
            return
        if anterior is not None or dec["estado"] > 0:
            gravedad = {0: "info", 1: "info", 2: "aviso", 3: "alarma"}[dec["estado"]]
            enviar_alerta("hidrologica", gravedad,
                          f"Estado del Kent en Kendal: {dec['estado_texto']}",
                          dec["recomendacion"] + "\n" + "\n".join(dec["fundamentos"]),
                          elemento="KNT-URB-PRT", datos={"recomendacion_id": self.rec_id, "estado": dec["estado"]})
        log.info("estado %s -> %s; recomendación %s", anterior, dec["estado_texto"], self.rec_id)

    def _publicar_diagnostico(self, hallazgos: list[dict]):
        actuales = {f"{h['codigo']}:{h['elemento']}": h for h in hallazgos}
        for clave, h in actuales.items():
            if clave not in self.diag_activos:
                enviar_alerta("diagnostico", "aviso", f"{h['codigo']} {h['modo_fallo']}",
                              f"{h['evidencia']} Efecto: {h['efecto']} Acción: {h['accion']}",
                              origen="MOD-004", elemento=h["elemento"], datos={"tags": h["tags"]})
        for clave, h in self.diag_activos.items():
            if clave not in actuales:
                enviar_alerta("diagnostico", "info", f"Resuelto: {h['codigo']} {h['modo_fallo']}",
                              "La condición ya no se cumple.", origen="MOD-004", elemento=h["elemento"])
        self.diag_activos = actuales

    _alertas_enviadas: set = set()

    def _alerta_unica(self, clave, categoria, gravedad, titulo, detalle):
        if clave not in self._alertas_enviadas:
            self._alertas_enviadas.add(clave)
            enviar_alerta(categoria, gravedad, titulo, detalle, origen="MOD-002", elemento="EST-730506")


# ---------------------------------------------------------------- API

# Las entradas de la API van a nivel de módulo: con «from __future__ import
# annotations», FastAPI no resuelve clases definidas dentro de una función y
# la página /docs falla al generar /openapi.json.
class EntradaARX(BaseModel):
    VB: list[float]
    BOW: list[float] | None = None
    SPR: list[float] | None = None
    MNT: list[float] | None = None
    P: list[float]
    variante: str = "completo"


class EntradaSINDy(BaseModel):
    h0: float
    lluvia_mm_15min: list[float]


def crear_api(motor: Motor):
    from fastapi import FastAPI, HTTPException

    app = FastAPI(title="Gemelo Kent · servicio de modelos", version="1.0")

    @app.get("/salud")
    def salud():
        return {"estado": "ok", "MOD-002": bool(motor.mod002), "MOD-001": bool(motor.mod001),
                "ultimo_ciclo": motor.resultado.get("ts")}

    @app.get("/modelos")
    def listar():
        out = []
        for m in (motor.mod001, motor.mod002):
            if m:
                out.append({"id": m["id"], "version": m["version"], "fecha_calibracion": m["fecha_calibracion"],
                            "fichero": m["_fichero"], "rango_validado_m": m["rango_validado_m"]})
        out.append({"id": "MOD-003", "version": "1.0", "tipo": "reglas de decisión sobre MOD-002"})
        out.append({"id": "MOD-004", "version": "1.0", "tipo": "diagnóstico por reglas (FMECA)"})
        return out

    @app.get("/modelos/{id_modelo}")
    def ficha(id_modelo: str):
        m = {"MOD-001": motor.mod001, "MOD-002": motor.mod002}.get(id_modelo)
        if not m:
            raise HTTPException(404, "modelo no calibrado o inexistente")
        return m

    @app.get("/estado")
    def estado():
        return motor.resultado

    @app.post("/modelos/MOD-002/ejecutar")
    def ejecutar_arx(e: EntradaARX):
        """Entradas: las últimas 25 muestras de 15 min (6 h) de cada señal,
        de la más antigua a la más reciente. Salidas: nivel a 1 y 2 h."""
        if not motor.arx:
            raise HTTPException(409, "MOD-002 sin calibrar")
        df = pd.DataFrame({k: v for k, v in e.model_dump().items() if isinstance(v, list)})
        for c in ("BOW", "SPR", "MNT"):
            if c not in df:
                df[c] = np.nan
        X = N.matriz_arx(df, motor.arx[(e.variante, 4)].aguas_arriba).iloc[[-1]]
        p1 = float(motor.arx[(e.variante, 4)].predecir(X)[0])
        p2 = float(motor.arx[(e.variante, 8)].predecir(X)[0])
        return {"pred_1h_m": p1, "pred_2h_m": p2, "sigma_1h_m": motor.arx[(e.variante, 4)].sigma,
                "sigma_2h_m": motor.arx[(e.variante, 8)].sigma, "version": motor.mod002["version"]}

    @app.post("/modelos/MOD-001/simular")
    def simular(e: EntradaSINDy):
        """¿Qué pasaría si...? Nivel del Mint ante una lluvia supuesta."""
        if not motor.mod001:
            raise HTTPException(409, "MOD-001 sin calibrar")
        p = motor.mod001["parametros"]
        lluvia = pd.Series(e.lluvia_mm_15min)
        p_ret = lluvia.shift(p["retardo_pasos"]).rolling(4, min_periods=1).mean().fillna(0).to_numpy()
        h = N.simular_sindy(p, e.h0, p_ret)
        return {"nivel_m": [round(x, 4) for x in h], "ecuacion": p["ecuacion"], "paso_min": 15}

    @app.post("/recargar")
    def recargar():
        motor.recargar()
        return listar()

    return app


def main():
    import uvicorn

    parada = Parada()
    motor = Motor()
    esperar_influx(motor.influx, log)
    mqtt = cliente_mqtt("MODELOS", on_message=motor.al_mensaje, suscripciones=[f"{PREFIJO}/+/+"],
                        will_tema=f"{PREFIJO}/GD/SALUD/modelos")
    motor.sembrar_desde_historian()
    api = crear_api(motor)
    hilo = threading.Thread(target=uvicorn.run, args=(api,),
                            kwargs={"host": "0.0.0.0", "port": 8001, "log_level": "warning"}, daemon=True)
    hilo.start()
    ultimo_latido = 0.0
    while parada.activa:
        try:
            motor.ciclo(mqtt)
        except Exception as e:  # noqa: BLE001
            log.exception("error en el ciclo de modelos: %s", e)
        if time.time() - ultimo_latido > 15:
            latido(mqtt, PREFIJO, {"MOD-002": motor.mod002["version"] if motor.mod002 else None})
            ultimo_latido = time.time()
        parada.dormir(2)
    publicar(mqtt, f"{PREFIJO}/GD/SALUD/modelos",
             {"type": "heartbeat", "servicio": "modelos", "estado": "parado", "ts": ahora_iso()}, retain=True)
    mqtt.loop_stop()


if __name__ == "__main__":
    main()
