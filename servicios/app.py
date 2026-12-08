"""Servicios de usuario y punto único de acceso del gemelo.

Reúne, detrás de una sola dirección (http://localhost:8000):
  - SRV-ALR  servicio central de notificaciones y alertas, con API para que
             cualquier componente las genere, categorías, gravedad y filtro
             por rol (guía 4.8)
  - SRV-REC  recomendación del gemelo y respuesta del técnico de guardia:
             es el lazo de retorno hacia el mundo físico. Al aceptarla se abre
             un plan de actuación con las tareas de ese estado, que el técnico
             va marcando como hechas (y la maqueta muestra las barreras)
  - SRV-PREV estado actual, previsiones e histórico
  - SRV-MAQ  maqueta digital con el estado en vivo de cada elemento y
             detección de discrepancias con la configuración real (as-built)
  - SGD      salud del propio gemelo, ensayos y auditoría (solo administrador)

Los permisos dependen del rol, no del dispositivo: administrador, operador
(técnico de guardia) y usuario (consulta).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import sys
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from comun.catalogo import PREFIJO, ahora_iso, catalogo, mensaje, parsear_ts, tag_de_tema, tema  # noqa: E402
from comun.infra import Influx, cliente_mqtt, latido, publicar, registro  # noqa: E402

log = registro("servicios")
REGISTROS = Path(os.environ.get("REGISTROS", "/registros"))
REGISTROS.mkdir(parents=True, exist_ok=True)
TOKEN_INTERNO = os.environ.get("TOKEN_INTERNO", "")
LATIDO_MAX_S = int(os.environ.get("LATIDO_MAX_S", "90"))

ROLES = {"administrador": 3, "operador": 2, "usuario": 1}
CATEGORIAS_POR_ROL = {
    "usuario": {"hidrologica"},
    "operador": {"hidrologica", "diagnostico", "maqueta"},
    "administrador": {"hidrologica", "diagnostico", "maqueta", "sistema", "modelo"},
}

# ---------------------------------------------------------------- usuarios

def _cargar_usuarios() -> dict:
    f = RAIZ / "config" / "usuarios.json"
    return json.loads(f.read_text(encoding="utf-8"))["usuarios"] if f.exists() else {}


USUARIOS = _cargar_usuarios()


def verificar_clave(clave: str, registro_usuario: dict) -> bool:
    sal = bytes.fromhex(registro_usuario["sal"])
    h = hashlib.pbkdf2_hmac("sha256", clave.encode(), sal, 200_000).hex()
    return hmac.compare_digest(h, registro_usuario["hash"])


_ultimo_acceso: dict[str, float] = {}
SECRETO = (os.environ.get("SECRETO_SESION") or os.environ.get("TOKEN_INTERNO") or "secreto-de-laboratorio").encode()
DURACION_SESION_S = 8 * 3600  # un turno de guardia


def firmar(nombre: str, rol: str) -> str:
    cuerpo = base64.urlsafe_b64encode(json.dumps({"u": nombre, "r": rol, "exp": int(time.time()) + DURACION_SESION_S}).encode()).decode()
    firma = hmac.new(SECRETO, cuerpo.encode(), hashlib.sha256).hexdigest()
    return f"{cuerpo}.{firma}"


def leer_sesion(token: str) -> dict | None:
    try:
        cuerpo, firma = token.rsplit(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(firma, hmac.new(SECRETO, cuerpo.encode(), hashlib.sha256).hexdigest()):
        return None
    datos = json.loads(base64.urlsafe_b64decode(cuerpo.encode()))
    if datos["exp"] < time.time() or datos["u"] not in USUARIOS:
        return None
    return {"nombre": datos["u"], "rol": USUARIOS[datos["u"]]["rol"]}


def usuario_actual(request: Request) -> dict:
    """Acepta la cookie de sesión firmada (interfaz web) o HTTP Basic
    (herramientas y pruebas). Sin credenciales válidas: 401."""
    sesion = leer_sesion(request.cookies.get("sesion_kent", ""))
    if sesion:
        return sesion
    cab = request.headers.get("authorization", "")
    if cab.lower().startswith("basic "):
        try:
            nombre, clave = base64.b64decode(cab[6:]).decode().split(":", 1)
        except (ValueError, UnicodeDecodeError):
            nombre, clave = "", ""
        reg = USUARIOS.get(nombre)
        if reg and verificar_clave(clave, reg):
            if time.time() - _ultimo_acceso.get(nombre, 0) > 3600:
                auditar("inicio_sesion", nombre, {"ip": request.client.host if request.client else None, "via": "basic"})
            _ultimo_acceso[nombre] = time.time()
            return {"nombre": nombre, "rol": reg["rol"]}
        auditar("acceso_denegado", nombre or "-", {"ip": request.client.host if request.client else None})
    raise HTTPException(401, "Identifícate")


def requiere(rol_min: str):
    def dep(u: dict = Depends(usuario_actual)):
        if ROLES[u["rol"]] < ROLES[rol_min]:
            raise HTTPException(403, f"Hace falta el rol {rol_min}")
        return u
    return dep


# ---------------------------------------------------------------- auditoría

def auditar(evento: str, usuario: str, datos: dict | None = None):
    linea = {"ts": ahora_iso(), "evento": evento, "usuario": usuario, **(datos or {})}
    with open(REGISTROS / "auditoria.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(linea, ensure_ascii=False) + "\n")
    log.info("AUDITORIA %s %s %s", evento, usuario, datos or "")


# ---------------------------------------------------------------- estado compartido

class Estado:
    def __init__(self):
        self.ultimos: dict[str, dict] = {}
        self.salud: dict[str, dict] = {}
        self.asbuilt: dict[str, dict] = {}
        self.recomendacion: dict | None = None
        self.respuestas: list[dict] = []
        self.actuacion: dict | None = None
        f = REGISTROS / "actuacion.json"
        if f.exists():
            try:
                self.actuacion = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                pass
        self.alertas: deque = deque(maxlen=1000)
        self.clientes: set[asyncio.Queue] = set()
        self.bucle: asyncio.AbstractEventLoop | None = None
        self.sin_latido: set[str] = set()
        self.discrepancias: set[str] = set()
        f = REGISTROS / "alertas.jsonl"
        if f.exists():
            for linea in f.read_text(encoding="utf-8").splitlines()[-500:]:
                try:
                    self.alertas.append(json.loads(linea))
                except ValueError:
                    pass

    def difundir(self, tipo: str, datos: dict):
        if not self.bucle:
            return
        evento = {"tipo": tipo, "datos": datos}
        for q in list(self.clientes):
            self.bucle.call_soon_threadsafe(q.put_nowait, evento)


E = Estado()
ESTRUCTURA = json.loads((RAIZ / "maqueta" / "estructura.json").read_text(encoding="utf-8"))
ELEMENTOS = {e["id"]: e for e in ESTRUCTURA["elementos"]}


def nueva_alerta(categoria, gravedad, titulo, detalle, origen, elemento=None, datos=None) -> dict:
    a = {"id": str(uuid.uuid4())[:8], "ts": ahora_iso(), "categoria": categoria, "gravedad": gravedad,
         "titulo": titulo, "detalle": detalle, "origen": origen, "elemento": elemento, "datos": datos or {},
         "reconocida_por": None}
    E.alertas.append(a)
    with open(REGISTROS / "alertas.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(a, ensure_ascii=False) + "\n")
    E.difundir("alerta", a)
    log.info("ALERTA [%s/%s] %s", categoria, gravedad, titulo)
    return a


# ---------------------------------------------------------------- bus

def comparar_asbuilt(resumen: dict):
    """Compara la ficha que publica la EA con la configuración documentada
    en la maqueta. Si no coinciden, la maqueta está desactualizada o la
    estación ha cambiado: en los dos casos hay que saberlo."""
    est = resumen.get("estacion")
    el = ELEMENTOS.get(f"EST-{est}")
    if not el:
        return
    doc = el["atributos"]
    diferencias = []
    if resumen.get("estado") and resumen["estado"] != doc.get("estado"):
        diferencias.append(f"estado {doc.get('estado')} → {resumen['estado']}")
    for campo in ("datum_m", "maximo_registro_m"):
        real = resumen.get(campo)
        if real is not None and doc.get(campo) is not None and abs(float(real) - float(doc[campo])) > 1e-3:
            diferencias.append(f"{campo} {doc[campo]} → {real}")
    rt = resumen.get("rango_tipico_m") or [None, None]
    if all(x is not None for x in rt) and doc.get("rango_tipico_m"):
        if any(abs(float(a) - float(b)) > 1e-3 for a, b in zip(rt, doc["rango_tipico_m"])):
            diferencias.append(f"rango típico {doc['rango_tipico_m']} → {rt}")
    clave = f"{est}:{'|'.join(diferencias)}"
    if diferencias and clave not in E.discrepancias:
        E.discrepancias.add(clave)
        nueva_alerta("maqueta", "aviso", f"Discrepancia de configuración en {el['nombre']}",
                     "La configuración publicada por la Environment Agency no coincide con la maqueta: "
                     + "; ".join(diferencias) + ". Actualizar maqueta/estructura.json y, si afecta a los rangos, "
                     "revalidar los modelos.", "SRV-MAQ", el["id"], {"diferencias": diferencias})


def al_mensaje(cl, userdata, msg):
    try:
        carga = json.loads(msg.payload)
    except ValueError:
        return
    t = msg.topic
    if carga.get("type") == "heartbeat":
        servicio = carga.get("servicio") or t.rsplit("/", 1)[-1]
        carga["recibido"] = time.time()
        E.salud[servicio] = carga
        return
    if "/GD/ASBUILT/" in t:
        E.asbuilt[carga.get("estacion")] = carga
        comparar_asbuilt(carga)
        return
    if carga.get("type") != "tag":
        return
    b = carga["body"]
    tag = b.get("t") or tag_de_tema(t)
    E.ultimos[tag] = b
    if tag == "GD.KENT.recommendation":
        # Mismo id: se actualizan los fundamentos y se conserva la respuesta del técnico.
        if E.recomendacion and E.recomendacion.get("id") == b.get("id") and "respuesta" in E.recomendacion:
            b["respuesta"] = E.recomendacion["respuesta"]
        E.recomendacion = b
        E.difundir("recomendacion", b)
    else:
        E.difundir("tag", b)


def vigilante_latidos(mqtt):
    """Monitorización del propio gemelo: si un servicio deja de latir, avisa."""
    esperados = ["conector-ea", "conector-openmeteo", "historian", "modelos"]
    arranque = time.time()
    while True:
        time.sleep(10)
        latido(mqtt, PREFIJO, {"alertas": len(E.alertas)})
        if time.time() - arranque < 60:
            continue
        for s in esperados:
            h = E.salud.get(s)
            vivo = h and h.get("estado") == "vivo" and time.time() - h.get("recibido", 0) < LATIDO_MAX_S
            if not vivo and s not in E.sin_latido:
                E.sin_latido.add(s)
                nueva_alerta("sistema", "alarma", f"Servicio sin latido: {s}",
                             f"No se recibe el latido de {s} desde hace más de {LATIDO_MAX_S} s "
                             f"(último estado: {h.get('estado') if h else 'nunca recibido'}).", "SGD")
            elif vivo and s in E.sin_latido:
                E.sin_latido.discard(s)
                nueva_alerta("sistema", "info", f"Servicio recuperado: {s}", "Vuelve a llegar su latido.", "SGD")


MQTT = None


def sembrar_estado():
    """Al arrancar, rellena la caché con la última muestra de cada señal del
    historian para que la interfaz no salga vacía hasta la próxima lectura."""
    try:
        filas = Influx().consultar("SELECT v, s, q, k FROM senal WHERE time > now() - 2d GROUP BY \"tag\" ORDER BY time DESC LIMIT 1")
    except Exception as e:  # noqa: BLE001
        log.warning("no se pudo sembrar la caché desde el historian: %s", e)
        return
    from datetime import datetime, timezone
    for f in filas:
        ts = datetime.fromtimestamp(f["time"] / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        v = f.get("v") if f.get("v") is not None else f.get("s")
        E.ultimos.setdefault(f["tag"], {"t": f["tag"], "v": v, "q": int(f.get("q") or 0), "k": int(f.get("k") or 0), "ts": ts})
    log.info("caché sembrada con %d señales del historian", len(filas))


# ---------------------------------------------------------------- API

@asynccontextmanager
async def ciclo_de_vida(_app):
    """Arranque y parada del servicio (sustituye a on_event, ya obsoleto en FastAPI)."""
    await arrancar()
    yield
    parar()


app = FastAPI(title="Gemelo digital del río Kent en Kendal", version="1.0", lifespan=ciclo_de_vida)


async def arrancar():
    global MQTT
    E.bucle = asyncio.get_running_loop()
    MQTT = cliente_mqtt("SERVICIOS", on_message=al_mensaje, suscripciones=[f"{PREFIJO}/#"],
                        will_tema=f"{PREFIJO}/GD/SALUD/servicios")
    threading.Thread(target=vigilante_latidos, args=(MQTT,), daemon=True).start()
    threading.Thread(target=sembrar_estado, daemon=True).start()
    auditar("arranque_servicio", "sistema")


def parar():
    auditar("parada_servicio", "sistema")
    if MQTT:
        publicar(MQTT, f"{PREFIJO}/GD/SALUD/servicios",
                 {"type": "heartbeat", "servicio": "servicios", "estado": "parado", "ts": ahora_iso()}, retain=True)


def respuesta(datos=None, mensaje_txt="ok", estado="ok", errores=None):
    """Envoltura homogénea {estado, mensaje, datos, errores} (guía 4.5.3)."""
    return {"estado": estado, "mensaje": mensaje_txt, "datos": datos, "errores": errores or []}


@app.get("/api/yo")
def yo(u=Depends(usuario_actual)):
    return respuesta(u)


@app.get("/api/estado")
def estado(u=Depends(usuario_actual)):
    cat = catalogo()
    senales = {t: {**m, "unidad": cat.get(t, {}).get("unidad"), "elemento": cat.get(t, {}).get("elemento")}
               for t, m in E.ultimos.items()}
    return respuesta({"senales": senales, "recomendacion": E.recomendacion,
                      "estado": E.ultimos.get("GD.KENT.state"), "actuacion": E.actuacion})


@app.get("/api/historico")
def historico(tag: str, horas: int = 48, u=Depends(usuario_actual)):
    if tag not in catalogo():
        raise HTTPException(404, "tag desconocido")
    horas = max(1, min(horas, 24 * 60))
    filas = Influx().consultar(
        f"SELECT v, q, k, ensayo FROM senal WHERE \"tag\"='{tag}' AND time > now() - {horas}h")
    return respuesta([{"ts": f["time"], "v": f.get("v"), "q": f.get("q"), "k": f.get("k"),
                       "ensayo": f.get("ensayo") == "true"} for f in filas])


@app.get("/api/historico_reciente")
def historico_reciente(tag: str, pasos: int = 192, u=Depends(usuario_actual)):
    """Las últimas N muestras, sin depender del reloj (útil en reproducción)."""
    if tag not in catalogo():
        raise HTTPException(404, "tag desconocido")
    filas = Influx().consultar(
        f"SELECT v, q, k FROM senal WHERE \"tag\"='{tag}' ORDER BY time DESC LIMIT {max(1, min(pasos, 5000))}")
    return respuesta([{"ts": f["time"], "v": f.get("v"), "q": f.get("q"), "k": f.get("k")} for f in reversed(filas)])


class AlertaEntrada(BaseModel):
    categoria: str
    gravedad: str
    titulo: str
    detalle: str = ""
    origen: str = "desconocido"
    elemento: str | None = None
    datos: dict = {}


@app.post("/api/alertas")
def crear_alerta(a: AlertaEntrada, x_token_interno: str = Header(default="")):
    """Punto de entrada de alertas para cualquier componente del gemelo."""
    if not TOKEN_INTERNO or not hmac.compare_digest(x_token_interno, TOKEN_INTERNO):
        raise HTTPException(403, "token interno incorrecto")
    if a.gravedad not in ("info", "aviso", "alarma"):
        raise HTTPException(422, "gravedad: info | aviso | alarma")
    return respuesta(nueva_alerta(**a.model_dump()))


@app.get("/api/alertas")
def listar_alertas(limite: int = 100, u=Depends(usuario_actual)):
    visibles = CATEGORIAS_POR_ROL[u["rol"]]
    lista = [a for a in reversed(E.alertas) if a["categoria"] in visibles][:limite]
    return respuesta(lista)


@app.post("/api/alertas/{id_alerta}/reconocer")
def reconocer(id_alerta: str, u=Depends(requiere("operador"))):
    for a in E.alertas:
        if a["id"] == id_alerta:
            a["reconocida_por"] = u["nombre"]
            auditar("alerta_reconocida", u["nombre"], {"alerta": id_alerta})
            E.difundir("alerta", a)
            return respuesta(a)
    raise HTTPException(404, "alerta no encontrada")


class Respuesta(BaseModel):
    decision: str
    comentario: str = ""


@app.post("/api/recomendacion/{rec_id}/respuesta")
def responder(rec_id: str, r: Respuesta, u=Depends(requiere("operador"))):
    """El técnico acepta o rechaza la recomendación. La respuesta vuelve al
    bus (GD.KENT.recommendation.feedback), queda auditada y alimenta la
    revisión del modelo de decisión en el plan de sostenimiento."""
    if r.decision not in ("aceptada", "rechazada"):
        raise HTTPException(422, "decision: aceptada | rechazada")
    if not E.recomendacion or E.recomendacion.get("id") != rec_id:
        raise HTTPException(409, "esa recomendación ya no es la vigente")
    fb = {"recomendacion": rec_id, "decision": r.decision, "comentario": r.comentario[:500],
          "usuario": u["nombre"], "estado": E.recomendacion.get("estado_texto")}
    if MQTT:
        publicar(MQTT, tema("GD.KENT.recommendation.feedback"),
                 mensaje("GD.KENT.recommendation.feedback", json.dumps(fb, ensure_ascii=False), 0, 0, ahora_iso(),
                         fuente="IHM", **fb))
    E.respuestas.append({"ts": ahora_iso(), **fb})
    E.recomendacion["respuesta"] = fb
    auditar("respuesta_recomendacion", u["nombre"], fb)
    nueva_alerta("hidrologica", "info", f"Recomendación {r.decision} por {u['nombre']}",
                 r.comentario or "(sin comentario)", "SRV-REC", "KNT-URB-PRT", fb)
    if r.decision == "aceptada":
        abrir_actuacion(E.recomendacion, u["nombre"])
    return respuesta({**fb, "actuacion": E.actuacion})


# ---------------------------------------------------------------- plan de actuación
# Lo que hace el técnico cuando acepta una recomendación. Las tareas salen del
# protocolo de cada estado (las mismas acciones que propone MOD-003, separadas
# en pasos que se pueden marcar). La maqueta enseña las barreras, el equipo en el
# puente, las casas de la ribera (avisadas o no) y el paso cortado.
TAREAS = {
    1: [("guardia", "Confirmar la disponibilidad del equipo de guardia"),
        ("seguimiento", "Revisar el panel cada 15 minutos")],
    2: [("equipo", "Enviar el equipo de guardia a Victoria Bridge"),
        ("barreras_prep", "Llevar las barreras temporales a Victoria Bridge"),
        ("vecinos", "Avisar a los vecinos de las calles ribereñas")],
    3: [("barreras", "Montar las barreras en las dos orillas de Victoria Bridge"),
        ("paso", "Cortar el paso peatonal junto a Victoria Bridge"),
        ("emergencias", "Coordinar con los servicios de emergencia")],
}
RETIRADA = ("retirar", "Retirar las barreras y cerrar la actuación")


def guardar_actuacion():
    (REGISTROS / "actuacion.json").write_text(json.dumps(E.actuacion, ensure_ascii=False), encoding="utf-8")
    E.difundir("actuacion", E.actuacion or {})


def abrir_actuacion(rec: dict, usuario: str):
    """Abre (o actualiza) el plan con las tareas del estado de la recomendación.
    Lo ya hecho en un plan anterior se conserva; con NORMAL solo queda retirar."""
    nivel = int(rec.get("estado") or 0)
    previa = E.actuacion if E.actuacion and not E.actuacion.get("cerrada") else None
    if previa and previa.get("recomendacion") == rec.get("id"):
        return  # misma recomendación aceptada dos veces: el plan ya está abierto
    lista = TAREAS.get(nivel, [])
    if nivel == 0:
        if not previa:
            return  # nada que hacer: seguimiento ordinario
        lista = [RETIRADA]
    hechas = {t["id"]: t for t in (previa or {}).get("tareas", []) if t.get("hecha")}
    tareas = [hechas.pop(i, {"id": i, "texto": txt, "hecha": None}) for i, txt in lista]
    tareas += list(hechas.values())  # lo hecho antes sigue a la vista
    E.actuacion = {"id": (previa or {}).get("id") or str(uuid.uuid4())[:8], "recomendacion": rec.get("id"),
                   "estado": rec.get("estado_texto"), "nivel": nivel, "abierta": (previa or {}).get("abierta") or ahora_iso(),
                   "por": usuario, "cerrada": None, "tareas": tareas}
    auditar("actuacion_abierta", usuario, {"actuacion": E.actuacion["id"], "estado": rec.get("estado_texto"),
                                           "tareas": [t["id"] for t in tareas if not t["hecha"]]})
    guardar_actuacion()


def plan_maqueta() -> dict | None:
    """Lo que la maqueta necesita del plan abierto: qué tareas hay y cuáles están hechas."""
    a = E.actuacion
    if not a or a.get("cerrada"):
        return None
    return {"estado": a.get("estado"), "tareas": [{"id": t["id"], "texto": t["texto"], "hecha": bool(t.get("hecha"))} for t in a["tareas"]],
            "hechas": [t["id"] for t in a["tareas"] if t.get("hecha")]}


def barreras() -> str | None:
    """Lo que la maqueta debe dibujar en Victoria Bridge."""
    a = E.actuacion
    if not a or a.get("cerrada"):
        return None
    hechas = {t["id"] for t in a["tareas"] if t.get("hecha")}
    return "montadas" if "barreras" in hechas else "preparadas" if "barreras_prep" in hechas else None


@app.post("/api/actuacion/tareas/{tarea_id}")
def marcar_tarea(tarea_id: str, u=Depends(requiere("operador"))):
    a = E.actuacion
    if not a or a.get("cerrada"):
        raise HTTPException(409, "no hay ninguna actuación abierta")
    t = next((t for t in a["tareas"] if t["id"] == tarea_id), None)
    if not t:
        raise HTTPException(404, "esa tarea no está en el plan")
    if not t["hecha"]:
        t["hecha"] = {"ts": ahora_iso(), "usuario": u["nombre"]}
        auditar("tarea_hecha", u["nombre"], {"actuacion": a["id"], "tarea": tarea_id})
        nueva_alerta("hidrologica", "info", f"Actuación: {t['texto']}", f"Hecho por {u['nombre']}.",
                     "SRV-REC", "KNT-URB-PRT", {"actuacion": a["id"], "tarea": tarea_id})
        if tarea_id == RETIRADA[0]:
            a["cerrada"] = ahora_iso()
            auditar("actuacion_cerrada", u["nombre"], {"actuacion": a["id"]})
        guardar_actuacion()
    return respuesta(a)


@app.get("/api/maqueta")
def maqueta(u=Depends(usuario_actual)):
    """Estructura de la maqueta con el estado en vivo de cada elemento: el
    peor Q/K de sus tags decide el color en el visor 3D."""
    salida = []
    for el in ESTRUCTURA["elementos"]:
        vivos = {t: E.ultimos.get(t) for t in el.get("tags", []) if t in E.ultimos}
        peor = "sin_datos"
        if vivos:
            if any(m.get("q") == 1 for m in vivos.values()):
                peor = "comunicacion"
            elif any(m.get("k") not in (0, None) for m in vivos.values() if not str(m.get("t", "")).startswith("GD.")):
                peor = "incoherente"
            else:
                peor = "ok"
        salida.append({**el, "vivo": vivos, "salud": peor})
    return respuesta({"elementos": salida, "estado": E.ultimos.get("GD.KENT.state"), "barreras": barreras(), "plan": plan_maqueta(),
                      "asbuilt": E.asbuilt, "origen": ESTRUCTURA["origen_coordenadas"]})


@app.get("/api/salud")
def salud(u=Depends(requiere("administrador"))):
    ahora = time.time()
    return respuesta({s: {**h, "hace_s": round(ahora - h.get("recibido", ahora))} for s, h in E.salud.items()})


class Ensayo(BaseModel):
    tag: str
    modo: str
    valor: float = 0.0
    duracion_s: float = 300


@app.post("/api/ensayo")
def ensayo(e: Ensayo, u=Depends(requiere("administrador"))):
    """Provoca una anomalía controlada para la demostración (salto, deriva o
    corte de comunicación) o la termina (modo 'fin')."""
    if e.modo not in ("salto", "deriva", "corte", "fin") or e.tag not in catalogo():
        raise HTTPException(422, "modo: salto | deriva | corte | fin, sobre un tag del catálogo")
    publicar(MQTT, f"{PREFIJO}/GD/ENSAYO/cmd", e.model_dump())
    auditar("ensayo", u["nombre"], e.model_dump())
    nueva_alerta("sistema", "info", f"Ensayo {e.modo} en {e.tag}", f"Lanzado por {u['nombre']}: {e.model_dump()}", "SGD")
    return respuesta(e.model_dump())


@app.get("/api/auditoria")
def auditoria(limite: int = 200, u=Depends(requiere("administrador"))):
    f = REGISTROS / "auditoria.jsonl"
    lineas = f.read_text(encoding="utf-8").splitlines()[-limite:] if f.exists() else []
    return respuesta([json.loads(x) for x in reversed(lineas)])


@app.get("/api/eventos")
async def eventos(request: Request, u=Depends(usuario_actual)):
    """Notificaciones push (Server-Sent Events). Cada cliente solo recibe
    las alertas de las categorías de su rol."""
    q: asyncio.Queue = asyncio.Queue(maxsize=500)
    E.clientes.add(q)
    visibles = CATEGORIAS_POR_ROL[u["rol"]]

    async def flujo():
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": latido\n\n"
                    continue
                if ev["tipo"] == "alerta" and ev["datos"]["categoria"] not in visibles:
                    continue
                yield f"event: {ev['tipo']}\ndata: {json.dumps(ev['datos'], ensure_ascii=False)}\n\n"
        finally:
            E.clientes.discard(q)

    return StreamingResponse(flujo(), media_type="text/event-stream")


WEB = RAIZ / "servicios" / "web"
class SinCacheDeLaWeb:
    """La interfaz y la maqueta cambian al reconstruir: el navegador debe preguntar siempre
    (responde 304 si no ha cambiado), para no enseñar una versión vieja tras `arrancar`.
    Middleware ASGI puro: solo toca las cabeceras y no se mete en el flujo de eventos."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        ruta = scope.get("path", "") if scope["type"] == "http" else ""
        if not (ruta == "/" or ruta.startswith(("/web/", "/maqueta/"))):
            return await self.app(scope, receive, send)

        async def enviar(msg):
            if msg["type"] == "http.response.start":
                msg["headers"] = [(k, v) for k, v in msg.get("headers", []) if k.lower() != b"cache-control"] + [(b"cache-control", b"no-cache")]
            await send(msg)
        await self.app(scope, receive, enviar)


app.add_middleware(SinCacheDeLaWeb)
app.mount("/web", StaticFiles(directory=WEB), name="web")
app.mount("/maqueta", StaticFiles(directory=RAIZ / "maqueta"), name="maqueta")


class Credenciales(BaseModel):
    usuario: str
    clave: str


@app.post("/api/sesion")
def iniciar_sesion(c: Credenciales, request: Request):
    reg = USUARIOS.get(c.usuario)
    ip = request.client.host if request.client else None
    if not reg or not verificar_clave(c.clave, reg):
        auditar("acceso_denegado", c.usuario or "-", {"ip": ip})
        raise HTTPException(401, "Usuario o clave incorrectos")
    auditar("inicio_sesion", c.usuario, {"ip": ip, "via": "formulario"})
    r = JSONResponse(respuesta({"nombre": c.usuario, "rol": reg["rol"]}))
    r.set_cookie("sesion_kent", firmar(c.usuario, reg["rol"]), max_age=DURACION_SESION_S, httponly=True, samesite="strict")
    return r


@app.post("/api/sesion/cerrar")
def cerrar_sesion(u=Depends(usuario_actual)):
    auditar("cierre_sesion", u["nombre"])
    r = JSONResponse(respuesta(None, "sesión cerrada"))
    r.delete_cookie("sesion_kent")
    return r


@app.get("/entrar")
def entrar():
    return FileResponse(WEB / "entrar.html")


@app.get("/")
def portada(request: Request):
    if not leer_sesion(request.cookies.get("sesion_kent", "")):
        return RedirectResponse("/entrar")
    return FileResponse(WEB / "index.html")
