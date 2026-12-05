"""Calibración y validación de MOD-001 y MOD-002 con los datos reales.

Uso (dentro del contenedor de modelos):
    python modelos/calibrar.py                # datos del historian (InfluxDB)
    python modelos/calibrar.py --lago         # datos leídos del lago, sin InfluxDB
    python modelos/calibrar.py --version 1.1

Reparto de los datos: el periodo se ordena en el tiempo y se corta en dos.
El primer 70 % calibra; el 30 % final valida. Los datos de validación no se
usan para nada durante el ajuste, ni siquiera para elegir hiperparámetros.

Salidas:
    modelos/repositorio/MOD-001_v<version>.json   parámetros y metadatos
    modelos/repositorio/MOD-002_v<version>.json
    modelos/resultados/informe_calibracion.json   todas las métricas
    modelos/resultados/informe_calibracion.md     resumen legible
    modelos/resultados/fig_*.png                  figuras para la memoria
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from comun import vqk  # noqa: E402
from comun.catalogo import catalogo  # noqa: E402
from modelos import nucleo as N  # noqa: E402

REPO = RAIZ / "modelos" / "repositorio"
RES = RAIZ / "modelos" / "resultados"
FRACCION_CAL = 0.70


# ---------------------------------------------------------------- datos

def datos_influx() -> pd.DataFrame:
    from comun.infra import Influx
    inf = Influx()
    filas = inf.consultar(
        "SELECT v, q, k FROM senal WHERE ensayo='false' AND fuente='EA' AND time > now() - 90d GROUP BY \"tag\"")
    df = pd.DataFrame(filas)
    if df.empty:
        return df
    df["time"] = pd.to_datetime(df["time"], unit="ms", utc=True)
    return df


def datos_lago(lago: Path) -> pd.DataFrame:
    """Reconstruye las series desde las respuestas crudas de la API y vuelve
    a calcular K, igual que el conector. Sirve para recalibrar sin InfluxDB."""
    cat = {t["origen"].get("measure"): t for t in catalogo().values() if t["origen"]["sistema"] == "EA"}
    lecturas: dict[str, dict[str, float]] = {}
    for f in glob.glob(str(lago / "**" / "readings" / "**" / "*.json"), recursive=True) + \
            glob.glob(str(lago / "**" / "*_*-*.json"), recursive=True):
        try:
            crudo = json.loads(Path(f).read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        items = crudo.get("items", [])
        if not isinstance(items, list):
            continue
        for it in items:
            m = it.get("measure", "").rsplit("/", 1)[-1]
            if m in cat:
                lecturas.setdefault(m, {})[it["dateTime"]] = it.get("value")
    filas = []
    for m, serie in lecturas.items():
        d = cat[m]
        est = vqk.EstadoTag()
        for ts in sorted(serie):
            v = serie[ts]
            k = vqk.coherencia(v, d, est)
            filas.append({"time": ts, "tag": d["tag"], "v": v, "q": 0, "k": k})
    df = pd.DataFrame(filas)
    if not df.empty:
        df["time"] = pd.to_datetime(df["time"], utc=True)
    return df


def filtrar_utilizables(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    total = df.groupby("tag").size().to_dict()
    ok = df[[vqk.es_utilizable(int(q), int(k)) for q, k in zip(df["q"], df["k"])]].copy()
    ok["v"] = pd.to_numeric(ok["v"], errors="coerce")
    ok = ok.dropna(subset=["v"])
    descartes = {t: int(total[t] - (ok["tag"] == t).sum()) for t in total}
    return ok, {"muestras_totales": total, "descartadas_por_qk": descartes}


# ---------------------------------------------------------------- figuras

def figuras(df, corte, mods, sindy, sim_val, carpeta: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": 0.3, "figure.dpi": 150})
    rutas = []

    fig, ax = plt.subplots(2, 1, figsize=(9, 4.8), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    for c, color in (("VB", "#1f4e79"), ("BOW", "#5b9bd5"), ("SPR", "#70ad47"), ("MNT", "#ed7d31")):
        if df[c].notna().any():
            ax[0].plot(df.index, df[c], lw=0.9, color=color, label=N.COLUMNAS_NIVEL[c])
    ax[0].axhline(N.UMBRAL_AVISO, ls="--", color="#c00000", lw=0.8, label="umbral de aviso (2,0 m)")
    ax[0].axvline(corte, color="k", lw=1)
    ax[0].text(corte, ax[0].get_ylim()[1], "  calibración | validación", va="top", ha="center", fontsize=8,
               bbox=dict(fc="white", ec="none", alpha=0.8))
    ax[0].set_ylabel("nivel (m)")
    ax[0].legend(fontsize=7, ncol=3, loc="upper left")
    ax[1].bar(df.index, df["P"], width=0.01, color="#2e75b6")
    ax[1].set_ylabel("lluvia media\n(mm/15 min)")
    fig.tight_layout()
    rutas.append(carpeta / "fig_datos_periodo.png")
    fig.savefig(rutas[-1])
    plt.close(fig)

    val = df[df.index >= corte]
    for h, nombre in ((4, "1h"), (8, "2h")):
        m = mods["completo"].get(h) or mods["reducido"][h]
        X = N.matriz_arx(val, m.aguas_arriba)
        pred = pd.Series(m.predecir(X), index=val.index).shift(h)  # se dibuja en el instante previsto
        fig, ax = plt.subplots(figsize=(9, 3.4))
        ax.plot(val.index, val["VB"], color="k", lw=1.1, label="medido")
        ax.plot(val.index, val["VB"].shift(h), color="#a6a6a6", lw=0.9, ls=":", label=f"persistencia ({nombre} antes)")
        ax.plot(pred.index, pred, color="#c55a11", lw=1, label=f"MOD-002 a {nombre}")
        ax.set_ylabel("nivel en Victoria Bridge (m)")
        ax.set_title(f"Validación de MOD-002 a {nombre} sobre datos no usados en la calibración")
        ax.legend(fontsize=8)
        fig.tight_layout()
        rutas.append(carpeta / f"fig_mod002_validacion_{nombre}.png")
        fig.savefig(rutas[-1])
        plt.close(fig)

    if sim_val is not None:
        fig, ax = plt.subplots(figsize=(9, 3.2))
        ax.plot(val.index, val["MNT"], color="k", lw=1.1, label="medido (Mint Bridge)")
        ax.plot(sim_val.index, sim_val, color="#548235", lw=1, label="MOD-001 en simulación libre")
        ax.set_ylabel("nivel (m)")
        ax.set_title("MOD-001 (SINDy): " + sindy["ecuacion"], fontsize=8)
        ax.legend(fontsize=8)
        fig.tight_layout()
        rutas.append(carpeta / "fig_mod001_simulacion.png")
        fig.savefig(rutas[-1])
        plt.close(fig)
    return [f"modelos/resultados/{r.name}" for r in rutas]


# ---------------------------------------------------------------- principal

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lago", action="store_true", help="leer del lago en lugar de InfluxDB")
    ap.add_argument("--ruta-lago", default=os.environ.get("LAGO", str(RAIZ / "lago")))
    ap.add_argument("--version", default="1.0")
    a = ap.parse_args()
    REPO.mkdir(parents=True, exist_ok=True)
    RES.mkdir(parents=True, exist_ok=True)

    fuente = "lago" if a.lago else "influxdb"
    crudo = datos_lago(Path(a.ruta_lago)) if a.lago else datos_influx()
    if crudo.empty:
        sys.exit("No hay datos. Arranca el gemelo y deja que el conector rellene el histórico.")
    utiles, resumen_qk = filtrar_utilizables(crudo)
    df = N.rejilla(utiles)
    df = df.loc[df["VB"].first_valid_index():df["VB"].last_valid_index()]
    cobertura = {c: float(df[c].notna().mean()) for c in list(N.COLUMNAS_NIVEL) + ["P"]}
    aguas_arriba = [u for u in N.AGUAS_ARRIBA if cobertura[u] >= 0.80]
    print(f"Periodo: {df.index[0]} a {df.index[-1]} ({len(df)} pasos de 15 min)")
    print("Cobertura:", {k: f"{v:.0%}" for k, v in cobertura.items()})
    print("Entradas aguas arriba utilizables:", aguas_arriba or "ninguna")

    corte = df.index[int(len(df) * FRACCION_CAL)]
    cal, val = df[df.index < corte], df[df.index >= corte]

    # ---------------- MOD-002
    mods = {"completo": {}, "reducido": {}}
    met = {"completo": {}, "reducido": {}}
    for h in (4, 8):
        if aguas_arriba:
            mods["completo"][h] = N.ajustar_arx(cal, h, aguas_arriba)
        mods["reducido"][h] = N.ajustar_arx(cal, h, [])
        for var in ("completo", "reducido"):
            if h in mods[var]:
                m = mods[var][h]
                met[var][f"{h // 4}h"] = {
                    "calibracion": N.evaluar_arx(m, cal),
                    "validacion": N.evaluar_arx(m, val),
                    "validacion_en_subida": N.evaluar_arx(m, val, solo_subidas=True),
                }
    rango_val = [float(cal["VB"].min()), float(cal["VB"].max())]
    pico_val = {"max_medido_validacion_m": float(val["VB"].max()), "fecha": str(val["VB"].idxmax())}
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    periodo = {"inicio": str(df.index[0]), "fin": str(df.index[-1]), "corte": str(corte),
               "pasos_calibracion": int(len(cal)), "pasos_validacion": int(len(val))}
    mod002 = {
        "id": "MOD-002", "version": a.version, "fecha_calibracion": ahora, "fuente_datos": fuente,
        "periodo": periodo, "entradas_aguas_arriba": aguas_arriba,
        "variantes": {var: {str(h): m.a_dict() for h, m in d.items()} for var, d in mods.items()},
        "metricas": met,
        "rango_validado_m": rango_val, "rango_nominal_m": [1.032, 2.0],
        "criterio_aviso": "nivel previsto fuera del rango nominal",
        "criterio_alarma_modelo": "entradas fuera del rango validado: la previsión se marca como extrapolada",
    }
    (REPO / f"MOD-002_v{a.version}.json").write_text(json.dumps(mod002, indent=1, ensure_ascii=False), encoding="utf-8")

    # ---------------- MOD-001
    mod001, sim_val, met001 = None, None, None
    if cobertura["MNT"] >= 0.8 and cobertura["P"] >= 0.8:
        mejor = None
        for u in (0.0, 0.01, 0.02, 0.05, 0.1, 0.2):
            try:
                p = N.ajustar_sindy(cal["MNT"], cal["P"], umbral=u)
            except ValueError:
                continue
            sim = N.simular_sindy_serie(p, cal["MNT"], cal["P"])
            nse = N.metricas(cal["MNT"].to_numpy(), sim.to_numpy())["nse"]
            n_terminos = sum(1 for c in p["coeficientes"] if c != 0)
            # Se prefiere el modelo más sencillo salvo que el complejo sea claramente mejor.
            puntuacion = nse - 0.02 * n_terminos
            if not np.isnan(nse) and (mejor is None or puntuacion > mejor[0]):
                mejor = (puntuacion, p, nse)
        if mejor:
            params = mejor[1]
            sim_val = N.simular_sindy_serie(params, val["MNT"], val["P"])
            met001 = {"calibracion_simulacion_libre": N.metricas(cal["MNT"].to_numpy(),
                                                                 N.simular_sindy_serie(params, cal["MNT"], cal["P"]).to_numpy()),
                      "validacion_simulacion_libre": N.metricas(val["MNT"].to_numpy(), sim_val.to_numpy())}
            mod001 = {"id": "MOD-001", "version": a.version, "fecha_calibracion": ahora, "fuente_datos": fuente,
                      "periodo": periodo, "parametros": params, "metricas": met001,
                      "rango_validado_m": [float(cal["MNT"].min()), float(cal["MNT"].max())],
                      "rango_nominal_m": [0.18, 1.2]}
            (REPO / f"MOD-001_v{a.version}.json").write_text(json.dumps(mod001, indent=1, ensure_ascii=False), encoding="utf-8")

    rutas = figuras(df, corte, mods, mod001["parametros"] if mod001 else None, sim_val, RES)
    informe = {"fecha": ahora, "fuente": fuente, "periodo": periodo, "cobertura": cobertura,
               "calidad_del_dato": resumen_qk, "entradas_aguas_arriba": aguas_arriba,
               "MOD-002": met, "MOD-002_rango_validado_m": rango_val, "pico_en_validacion": pico_val,
               "MOD-001": {"ecuacion": mod001["parametros"]["ecuacion"], "retardo_pasos": mod001["parametros"]["retardo_pasos"],
                           "metricas": met001} if mod001 else "sin datos suficientes",
               "sigma_1h_m": mods["completo"].get(4, mods["reducido"][4]).sigma,
               "sigma_2h_m": mods["completo"].get(8, mods["reducido"][8]).sigma,
               "figuras": rutas}
    (RES / "informe_calibracion.json").write_text(json.dumps(informe, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (RES / "informe_calibracion.md").write_text(resumen_md(informe), encoding="utf-8")
    print(resumen_md(informe))


def resumen_md(inf: dict) -> str:
    L = [f"# Calibración {inf['fecha']}", "",
         f"Periodo {inf['periodo']['inicio']} a {inf['periodo']['fin']}; corte {inf['periodo']['corte']}.",
         f"Entradas aguas arriba: {', '.join(inf['entradas_aguas_arriba']) or 'ninguna'}.", "",
         "| Variante | Horizonte | Conjunto | MAE (cm) | RMSE (cm) | NSE | Habilidad vs persistencia | n |",
         "|---|---|---|---|---|---|---|---|"]
    for var, porh in inf["MOD-002"].items():
        for h, conj in porh.items():
            for nombre, m in conj.items():
                if m.get("n", 0) == 0:
                    continue
                L.append(f"| {var} | {h} | {nombre} | {m['mae_m'] * 100:.1f} | {m['rmse_m'] * 100:.1f} | "
                         f"{m['nse']:.3f} | {m.get('habilidad_vs_persistencia', float('nan')):.2f} | {m['n']} |")
    L += ["", f"Rango validado de MOD-002 (nivel en Victoria Bridge): {inf['MOD-002_rango_validado_m']}",
          f"Pico en validación: {inf['pico_en_validacion']}"]
    if isinstance(inf["MOD-001"], dict):
        m = inf["MOD-001"]["metricas"]["validacion_simulacion_libre"]
        L += ["", f"MOD-001: {inf['MOD-001']['ecuacion']} (retardo {inf['MOD-001']['retardo_pasos']} pasos)",
              f"Validación en simulación libre: MAE {m['mae_m'] * 100:.1f} cm, NSE {m['nse']:.3f}"]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
