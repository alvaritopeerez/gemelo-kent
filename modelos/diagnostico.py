"""MOD-004. Diagnóstico por reglas ligadas a modos de fallo.

Cada regla nace de una fila del análisis de modos de fallo (FMECA reducido)
que está en la ficha del modelo. Una regla recibe el estado actual de las
señales y devuelve, si se cumple, el modo de fallo, el elemento de la
maqueta afectado, las señales que lo delatan y la evidencia numérica.
"""

from __future__ import annotations

import math

MODOS_FALLO = {
    "FM-01": {"nombre": "Pérdida de comunicación con una estación",
              "efecto": "El gemelo deja de ver ese punto de la cuenca; la previsión pierde una entrada.",
              "accion": "Se usa la variante reducida de MOD-002. Comprobar el estado de la estación en la web de la EA."},
    "FM-02": {"nombre": "Sensor de nivel bloqueado",
              "efecto": "Una crecida podría pasar inadvertida en esa estación.",
              "accion": "Contrastar con las estaciones vecinas y comunicarlo al gestor de la red."},
    "FM-03": {"nombre": "Valor no físico (salto o fuera de rango)",
              "efecto": "Un dato erróneo podría disparar o tapar una alerta.",
              "accion": "La muestra no entra en los modelos. Revisar si se repite."},
    "FM-04": {"nombre": "Desviación persistente respecto al modelo en Victoria Bridge",
              "efecto": "El nivel medido no se parece a lo que la cuenca explica: deriva del sensor, "
                        "obstrucción bajo el puente o cambio del cauce.",
              "accion": "Inspección visual del puente y revisión del sensor. Si se confirma un cambio del cauce, revalidar MOD-002."},
    "FM-05": {"nombre": "Incoherencia hidráulica: sube Kendal sin que suba la cuenca",
              "efecto": "Subida local sin causa aguas arriba ni lluvia.",
              "accion": "Sospechar del sensor de Victoria Bridge o de un tapón local; verificar en campo."},
    "FM-06": {"nombre": "Pluviómetro discrepante",
              "efecto": "La lluvia media de la cuenca queda sesgada.",
              "accion": "Excluir el pluviómetro de la media hasta revisarlo."},
}


def _num(x):
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def diagnosticar(estado: dict) -> list[dict]:
    """`estado` contiene, por tag, el último mensaje {v, q, k, ts} y algunas
    magnitudes derivadas que prepara el servicio de modelos:
      cambio_1h[tag]        variación de nivel en la última hora (m)
      lluvia_3h[tag]        lluvia de cada pluviómetro en 3 h (mm)
      residuos_1h           lista con los últimos errores de la previsión a 1 h (m)
      sigma_1h              desviación típica del error a 1 h en calibración (m)
    """
    hallazgos = []
    ult = estado.get("ultimos", {})

    motivos = {"comunicacion": "la API no responde", "sin_datos": "la estación no publica lecturas",
               "obsoleto": "el último dato tiene más de cuatro periodos"}
    for tag, m in ult.items():
        if m.get("q") == 1:
            motivo = motivos.get(m.get("motivo")) or ("la estación no publica lecturas" if m.get("k") == 1 else "sin respuesta de la API")
            h = _h("FM-01", m.get("elemento"), [tag], f"Q=1 desde {m.get('ts')} ({motivo}).")
            if tag.endswith(".rainfall"):
                # Un pluviómetro no es entrada directa de MOD-002: solo cambia la lluvia media.
                h["efecto"] = "La lluvia media de la cuenca se calcula con los demás pluviómetros."
                h["accion"] = "Se excluye de la lluvia media hasta que vuelva. Comprobar el estado del pluviómetro en la web de la EA."
            hallazgos.append(h)
        elif m.get("k") == 20:
            hallazgos.append(_h("FM-02", m.get("elemento"), [tag], f"Mismo valor ({m.get('v')}) en 96 lecturas seguidas (24 h)."))
        elif m.get("k") in (30, 40, 50):
            hallazgos.append(_h("FM-03", m.get("elemento"), [tag], f"K={m.get('k')} con v={m.get('v')}."))

    res = estado.get("residuos_1h", [])
    s = estado.get("sigma_1h")
    if s and len(res) >= 3 and all(_num(r) and abs(r) > 3 * s for r in res[-3:]):
        signo = "por debajo" if res[-1] < 0 else "por encima"  # residuo = previsto - medido
        hallazgos.append(_h("FM-04", "SEN-730506-NIV", ["KENT_VB.level", "GD.KENT_VB.level_pred_1h"],
                            f"Las tres últimas previsiones a 1 h quedan {signo} de lo medido en más de 3σ "
                            f"(σ={s * 100:.1f} cm; residuos: {', '.join(f'{r * 100:+.0f}' for r in res[-3:])} cm)."))

    c = estado.get("cambio_1h", {})
    ll = estado.get("lluvia_3h", {})
    vb = c.get("KENT_VB.level")
    arriba = [c.get(t) for t in ("KENT_BOW.level", "SPRINT_SM.level", "MINT_MB.level") if _num(c.get(t))]
    lluvia_media = sum(v for v in ll.values() if _num(v)) / max(1, sum(1 for v in ll.values() if _num(v)))
    if _num(vb) and vb > 0.15 and arriba and all(abs(a) < 0.02 for a in arriba) and lluvia_media < 1.0:
        hallazgos.append(_h("FM-05", "SEN-730506-NIV", ["KENT_VB.level", "KENT_BOW.level", "SPRINT_SM.level", "MINT_MB.level"],
                            f"Victoria Bridge sube {vb * 100:.0f} cm en 1 h; aguas arriba cambia menos de 2 cm "
                            f"y la lluvia media en 3 h es {lluvia_media:.1f} mm."))

    validos = {t: v for t, v in ll.items() if _num(v)}
    if len(validos) >= 3:
        for t, v in validos.items():
            otros = [x for u, x in validos.items() if u != t]
            if v >= 10 and max(otros) < 1:
                hallazgos.append(_h("FM-06", t.split(".")[0].replace("_", "-"), [t],
                                    f"{v:.1f} mm en 3 h frente a menos de 1 mm en el resto de pluviómetros."))
    return hallazgos


def _h(codigo: str, elemento, tags: list[str], evidencia: str) -> dict:
    mf = MODOS_FALLO[codigo]
    return {"codigo": codigo, "modo_fallo": mf["nombre"], "elemento": elemento, "tags": tags,
            "evidencia": evidencia, "efecto": mf["efecto"], "accion": mf["accion"]}
