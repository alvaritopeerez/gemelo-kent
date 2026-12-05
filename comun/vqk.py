"""Calidad (Q) y coherencia (K) de cada muestra.

Sigue la estructura V/Q/K del capítulo 4.5.1 de la guía. Este módulo no
depende de MQTT ni de la red, así que se prueba sin levantar nada.

Q (calidad de comunicación)
    0  el camino entre la estación y el gemelo está sano
    1  fallo en alguna etapa: la API no responde o el dato está obsoleto

K (coherencia del valor)
    0   correcto
    1   no inicializado (todavía no ha llegado ninguna muestra)
    20  valor congelado: el mismo valor repetido durante demasiado tiempo
    30  fuera de rango superior (por encima del máximo con el margen)
    40  fuera de rango inferior
    50  salto no físico entre dos muestras consecutivas
    60  valor ausente (la estación publica la lectura sin valor)
    80  incoherencia entre estaciones (lo asigna el diagnóstico, MOD-004)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

K_OK = 0
K_NO_INIC = 1
K_CONGELADO = 20
K_RANGO_SUP = 30
K_RANGO_INF = 40
K_SALTO = 50
K_AUSENTE = 60
K_INCOHERENTE = 80

TEXTO_K = {
    K_OK: "correcto",
    K_NO_INIC: "no inicializado",
    K_CONGELADO: "valor congelado",
    K_RANGO_SUP: "fuera de rango superior",
    K_RANGO_INF: "fuera de rango inferior",
    K_SALTO: "salto no físico",
    K_AUSENTE: "valor ausente",
    K_INCOHERENTE: "incoherencia entre estaciones",
}

Q_OK = 0
Q_FALLO = 1

# Muestras idénticas seguidas a partir de las cuales se sospecha que el
# sensor está bloqueado. 96 muestras de 15 min son 24 horas: con caudal bajo, el nivel
# puede repetirse durante varias horas sin que el sensor falle.
N_CONGELADO = 96


@dataclass
class EstadoTag:
    """Memoria mínima que necesita el conector para evaluar K de un tag."""

    ultimo_valor: float | None = None
    repeticiones: int = 0
    historial: list = field(default_factory=list)


def coherencia(valor, definicion: dict, estado: EstadoTag) -> int:
    """Devuelve el código K de una muestra nueva y actualiza el estado.

    `definicion` es la entrada del catálogo de tags (rango, margen_rango,
    salto_max). La prioridad, si se dan varias condiciones a la vez, es:
    ausente > salto > fuera de rango > congelado > correcto.
    """
    if valor is None or (isinstance(valor, float) and math.isnan(valor)):
        return K_AUSENTE

    valor = float(valor)
    previo = estado.ultimo_valor

    if previo is not None and valor == previo:
        estado.repeticiones += 1
    else:
        estado.repeticiones = 0

    k = K_OK
    salto_max = definicion.get("salto_max")
    rango = definicion.get("rango")
    margen = definicion.get("margen_rango", 0.10) or 0.0

    if salto_max is not None and previo is not None and abs(valor - previo) > salto_max:
        k = K_SALTO
    elif rango is not None:
        lo, hi = rango
        if valor > hi * (1 + margen):
            k = K_RANGO_SUP
        elif valor < lo * (1 - margen):
            k = K_RANGO_INF

    if k == K_OK and estado.repeticiones >= N_CONGELADO and definicion.get("unidad") != "mm":
        # En lluvia, muchos ceros seguidos son lo normal: no se marca.
        k = K_CONGELADO

    estado.ultimo_valor = valor
    return k


def calidad(edad_s: float | None, periodo_s: int | None, fallo_comunicacion: bool) -> int:
    """Q=1 si la última petición falló o si el dato más reciente es viejo.

    Se tolera hasta cuatro periodos de antigüedad porque la Environment
    Agency publica con retraso variable (a veces más de 30 minutos).
    """
    if fallo_comunicacion:
        return Q_FALLO
    if edad_s is None or periodo_s is None:
        return Q_OK
    return Q_FALLO if edad_s > 4 * periodo_s else Q_OK


def es_utilizable(q: int, k: int) -> bool:
    """Una muestra entra en los modelos solo si la comunicación está sana y
    el valor es coherente. Fuera de rango superior se admite: en una crecida
    extraordinaria es justo el dato que más importa."""
    return q == Q_OK and k in (K_OK, K_RANGO_SUP)
