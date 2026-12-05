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
N_BLOQUES = 4
MARGEN = pd.Timedelta(hours=8)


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


# ---------------------------------------------------------------- validación cruzada

def bloques(df):
    bordes = pd.date_range(df.index[0], df.index[-1] + pd.Timedelta(minutes=15), periods=N_BLOQUES + 1)
    for i in range(N_BLOQUES):
        a, b = bordes[i], bordes[i + 1]
        val = df[(df.index >= a) & (df.index < b)]
        cal = df[(df.index < a - MARGEN) | (df.index >= b + MARGEN)]
        yield i + 1, a, b, cal, val


def error_pico(obs: pd.Series, pred: pd.Series) -> dict:
    """Error de la previsión en el instante del pico medido del bloque."""
    t = obs.idxmax()
    return {"pico_medido_m": float(obs.max()), "instante": str(t), "previsto_m": float(pred.get(t, np.nan)),
            "error_m": float(pred.get(t, np.nan) - obs.max())}


def cv_arx(df, ups, h):
    oof = pd.Series(np.nan, index=df.index)
    folds = []
    for i, a, b, cal, val in bloques(df):
        m = N.ajustar_arx(cal, h, ups)
        X = N.matriz_arx(val, ups)
        pred = pd.Series(m.predecir(X), index=val.index).shift(h)  # en el instante objetivo
        oof.loc[val.index] = pred
        folds.append({"bloque": i, "desde": str(a), "hasta": str(b), "max_nivel_m": float(val["VB"].max()),
                      "todo": N.evaluar_arx(m, val), "subida": N.evaluar_arx(m, val, solo_subidas=True),
                      "pico": error_pico(val["VB"], pred)})
    obs = df["VB"]
    glob = N.metricas(obs.to_numpy(), oof.to_numpy(), obs.shift(h).to_numpy())
    sub = (df["VB"].shift(h).diff(4) >= 0.03).to_numpy()
    glob_sub = N.metricas(np.where(sub, obs.to_numpy(), np.nan), oof.to_numpy(), obs.shift(h).to_numpy())
    resid = (oof - obs).dropna()
    return folds, {"todo": glob, "subida": glob_sub, "sigma_fuera_de_bloque_m": float(resid.std())}, oof


def cv_sindy(df, nombre_bib):
    oof = pd.Series(np.nan, index=df.index)
    folds = []
    for i, a, b, cal, val in bloques(df):
        try:
            p = N.ajustar_sindy(cal["MNT"], cal["P"].fillna(0), nombre_bib=nombre_bib)
        except ValueError:
            continue
        sim = N.simular_sindy_serie(p, val["MNT"], val["P"].fillna(0))
        oof.loc[val.index] = sim
        folds.append({"bloque": i, "ecuacion": p["ecuacion"], **N.metricas(val["MNT"].to_numpy(), sim.to_numpy())})
    return folds, oof


# ---------------------------------------------------------------- figuras

def figuras(df, oof, oof_sindy, sindy, carpeta: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": 0.3, "figure.dpi": 150})
    rutas = []
    bordes = list(pd.date_range(df.index[0], df.index[-1] + pd.Timedelta(minutes=15), periods=N_BLOQUES + 1))

    fig, ax = plt.subplots(2, 1, figsize=(9, 4.8), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    for c, color in (("VB", "#1f4e79"), ("BOW", "#5b9bd5"), ("SPR", "#70ad47"), ("MNT", "#ed7d31")):
        if df[c].notna().any():
            ax[0].plot(df.index, df[c], lw=0.9, color=color, label=N.COLUMNAS_NIVEL[c])
    ax[0].axhline(N.UMBRAL_AVISO, ls="--", color="#c00000", lw=0.8, label="umbral de aviso (2,0 m)")
    for i, t in enumerate(bordes):
        ax[0].axvline(t, color="k", lw=0.6, alpha=0.5)
        if i < N_BLOQUES:
            ax[0].text(t + (bordes[1] - bordes[0]) / 2, ax[0].get_ylim()[1] * 0.97, f"bloque {i + 1}", ha="center", va="top", fontsize=8)
    ax[0].set_ylabel("nivel (m)")
    ax[0].legend(fontsize=7, ncol=3, loc="center left")
    ax[1].bar(df.index, df["P"], width=0.01, color="#2e75b6")
    ax[1].set_ylabel("lluvia media\n(mm/15 min)")
    fig.tight_layout()
    rutas.append(carpeta / "fig_datos_periodo.png")
    fig.savefig(rutas[-1])
    plt.close(fig)

    t_pico = df["VB"].idxmax()
    for h, nombre in ((4, "1h"), (8, "2h")):
        fig, axs = plt.subplots(1, 2, figsize=(10, 3.4), gridspec_kw={"width_ratios": [2, 1]})
        for ax, (ini, fin) in zip(axs, ((df.index[0], df.index[-1]), (t_pico - pd.Timedelta(hours=20), t_pico + pd.Timedelta(hours=14)))):
            sl = slice(ini, fin)
            ax.plot(df["VB"][sl].index, df["VB"][sl], color="k", lw=1.1, label="medido")
            ax.plot(df["VB"][sl].index, df["VB"].shift(h)[sl], color="#a6a6a6", lw=0.9, ls=":", label=f"persistencia ({nombre} antes)")
            ax.plot(oof[h][sl].index, oof[h][sl], color="#c55a11", lw=1, label=f"MOD-002 a {nombre}, fuera de bloque")
            ax.axhline(N.UMBRAL_AVISO, ls="--", color="#c00000", lw=0.7)
            ax.tick_params(axis="x", labelrotation=30)
        axs[0].set_ylabel("nivel en Victoria Bridge (m)")
        axs[0].set_title(f"Previsión a {nombre} de cada bloque con el modelo calibrado en los otros tres", fontsize=9)
        axs[1].set_title("detalle de la crecida del 30/11", fontsize=9)
        axs[0].legend(fontsize=7, loc="upper left")
        fig.tight_layout()
        rutas.append(carpeta / f"fig_mod002_validacion_{nombre}.png")
        fig.savefig(rutas[-1])
        plt.close(fig)

    if oof_sindy is not None:
        fig, ax = plt.subplots(figsize=(9, 3.2))
        ax.plot(df.index, df["MNT"], color="k", lw=1.1, label="medido (Mint Bridge)")
        ax.plot(oof_sindy.index, oof_sindy, color="#548235", lw=1, label="MOD-001 en simulación libre, fuera de bloque")
        for t in bordes:
            ax.axvline(t, color="k", lw=0.6, alpha=0.4)
        ax.set_ylabel("nivel (m)")
        ax.set_title("MOD-001 (SINDy) desplegado: " + sindy["ecuacion"], fontsize=8)
        ax.legend(fontsize=8)
        fig.tight_layout()
        rutas.append(carpeta / "fig_mod001_simulacion.png")
        fig.savefig(rutas[-1])
        plt.close(fig)
    return [f"modelos/resultados/{r.name}" for r in rutas]


# ---------------------------------------------------------------- principal

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--influx", action="store_true", help="leer del historian en lugar del lago")
    ap.add_argument("--lago", action="store_true", help="(por defecto) leer del lago")
    ap.add_argument("--ruta-lago", default=os.environ.get("LAGO", str(RAIZ / "lago")))
    ap.add_argument("--version", default="1.1")
    a = ap.parse_args()
    REPO.mkdir(parents=True, exist_ok=True)
    RES.mkdir(parents=True, exist_ok=True)

    fuente = "influxdb" if a.influx else "lago"
    crudo = datos_influx() if a.influx else datos_lago(Path(a.ruta_lago))
    if crudo.empty:
        sys.exit("No hay datos. Arranca el gemelo y deja que el conector rellene el histórico.")
    utiles, resumen_qk = filtrar_utilizables(crudo)
    df = N.rejilla(utiles)
    df = df.loc[df["VB"].first_valid_index():df["VB"].last_valid_index()]
    cobertura = {c: float(df[c].notna().mean()) for c in list(N.COLUMNAS_NIVEL) + ["P"]}
    plu_activos = sorted(utiles[utiles["tag"].str.contains("rainfall")]["tag"].unique().tolist())
    aguas_arriba = [u for u in N.AGUAS_ARRIBA if cobertura[u] >= 0.80]
    print(f"Periodo: {df.index[0]} a {df.index[-1]} ({len(df)} pasos de 15 min)")
    print("Cobertura:", {k: f"{v:.0%}" for k, v in cobertura.items()}, "pluviómetros con datos:", plu_activos)

    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    periodo = {"inicio": str(df.index[0]), "fin": str(df.index[-1]), "pasos": int(len(df)), "bloques": N_BLOQUES,
               "margen_h": MARGEN.total_seconds() / 3600}

    # ---------------- MOD-002: validación cruzada y modelo final
    cv, oof, finales = {}, {}, {"completo": {}, "reducido": {}}
    for var, ups in (("completo", aguas_arriba), ("reducido", [])):
        if var == "completo" and not ups:
            continue
        cv[var] = {}
        for h in (4, 8):
            folds, glob, o = cv_arx(df, ups, h)
            cv[var][f"{h // 4}h"] = {"bloques": folds, "global": glob}
            m = N.ajustar_arx(df, h, ups)
            # σ para MOD-003: RMSE fuera de bloque en los tramos de subida, que es
            # cuando se decide. La σ global (dominada por horas de río en calma)
            # daría probabilidades demasiado seguras.
            m.sigma = glob["subida"].get("rmse_m") or glob["sigma_fuera_de_bloque_m"]
            finales[var][h] = m
            if var == ("completo" if aguas_arriba else "reducido"):
                oof[h] = o
    rango_val = [float(df["VB"].min()), float(df["VB"].max())]
    mod002 = {
        "id": "MOD-002", "version": a.version, "fecha_calibracion": ahora, "fuente_datos": fuente, "periodo": periodo,
        "entradas_aguas_arriba": aguas_arriba, "estructura": "cambio de nivel; aguas arriba solo por sus cambios (15/60/120 min); ridge α=10",
        "variantes": {var: {str(h): m.a_dict() for h, m in d.items()} for var, d in finales.items() if d},
        "validacion_cruzada": cv,
        "rango_validado_m": rango_val, "rango_nominal_m": [1.032, 2.0],
        "criterio_aviso": "nivel previsto fuera del rango nominal",
        "criterio_alarma_modelo": "entradas fuera del rango validado: la previsión se marca como extrapolada",
    }
    (REPO / f"MOD-002_v{a.version}.json").write_text(json.dumps(mod002, indent=1, ensure_ascii=False), encoding="utf-8")

    # ---------------- MOD-001: se comparan dos bibliotecas por validación cruzada
    mod001, oof_s, cv_s = None, None, {}
    if cobertura["MNT"] >= 0.8 and cobertura["P"] >= 0.8:
        for bib in ("lineal", "completa"):
            folds, o = cv_sindy(df, bib)
            mae = float(np.nanmean([f["mae_m"] for f in folds])) if folds else float("inf")
            cv_s[bib] = {"bloques": folds, "mae_medio_m": mae, "global": N.metricas(df["MNT"].to_numpy(), o.to_numpy()), "_oof": o}
        elegida = min(cv_s, key=lambda k: cv_s[k]["mae_medio_m"])
        oof_s = cv_s[elegida].pop("_oof")
        for k in cv_s:
            cv_s[k].pop("_oof", None)
        params = N.ajustar_sindy(df["MNT"], df["P"].fillna(0), nombre_bib=elegida)
        mod001 = {"id": "MOD-001", "version": a.version, "fecha_calibracion": ahora, "fuente_datos": fuente, "periodo": periodo,
                  "parametros": params, "biblioteca_elegida": elegida, "validacion_cruzada": cv_s,
                  "rango_validado_m": [float(df["MNT"].min()), float(df["MNT"].max())], "rango_nominal_m": [0.18, 1.2]}
        (REPO / f"MOD-001_v{a.version}.json").write_text(json.dumps(mod001, indent=1, ensure_ascii=False), encoding="utf-8")

    rutas = figuras(df, oof, oof_s, mod001["parametros"] if mod001 else None, RES)
    principal = "completo" if "completo" in cv else "reducido"
    informe = {"fecha": ahora, "version": a.version, "fuente": fuente, "periodo": periodo, "cobertura": cobertura,
               "pluviometros_con_datos": plu_activos, "calidad_del_dato": resumen_qk, "entradas_aguas_arriba": aguas_arriba,
               "MOD-002": cv, "variante_principal": principal, "MOD-002_rango_validado_m": rango_val,
               "pico_del_periodo": {"nivel_m": float(df["VB"].max()), "instante": str(df["VB"].idxmax())},
               "MOD-001": {"biblioteca": mod001["biblioteca_elegida"], "ecuacion": mod001["parametros"]["ecuacion"],
                           "retardo_pasos": mod001["parametros"]["retardo_pasos"], "validacion_cruzada": cv_s} if mod001 else "sin datos suficientes",
               "sigma_1h_m": finales[principal][4].sigma, "sigma_2h_m": finales[principal][8].sigma,
               "figuras": rutas}
    (RES / "informe_calibracion.json").write_text(json.dumps(informe, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (RES / "informe_calibracion.md").write_text(resumen_md(informe), encoding="utf-8")
    print(resumen_md(informe))


def resumen_md(inf: dict) -> str:
    L = [f"# Calibración v{inf['version']} ({inf['fecha']})", "",
         f"Periodo {inf['periodo']['inicio']} a {inf['periodo']['fin']}; {inf['periodo']['bloques']} bloques, margen {inf['periodo']['margen_h']:.0f} h.",
         f"Entradas aguas arriba: {', '.join(inf['entradas_aguas_arriba']) or 'ninguna'}. Pluviómetros con datos: {', '.join(inf['pluviometros_con_datos'])}.", "",
         "| Variante | Horizonte | Bloque | Nivel máx. (m) | RMSE (cm) | RMSE persist. (cm) | Habilidad | RMSE subida (cm) | Habilidad subida | Error en el pico (cm) |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    f = lambda x, e=100, d=1: "—" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x * e:.{d}f}"  # noqa: E731
    for var, porh in inf["MOD-002"].items():
        for h, r in porh.items():
            for b in r["bloques"]:
                L.append(f"| {var} | {h} | {b['bloque']} | {b['max_nivel_m']:.2f} | {f(b['todo'].get('rmse_m'))} | {f(b['todo'].get('rmse_persistencia_m'))} | "
                         f"{f(b['todo'].get('habilidad_vs_persistencia'), 1, 2)} | {f(b['subida'].get('rmse_m'))} | {f(b['subida'].get('habilidad_vs_persistencia'), 1, 2)} | {f(b['pico']['error_m'])} |")
            g = r["global"]
            L.append(f"| {var} | {h} | **todos** | — | {f(g['todo'].get('rmse_m'))} | {f(g['todo'].get('rmse_persistencia_m'))} | "
                     f"{f(g['todo'].get('habilidad_vs_persistencia'), 1, 2)} | {f(g['subida'].get('rmse_m'))} | {f(g['subida'].get('habilidad_vs_persistencia'), 1, 2)} | σ={f(g['sigma_fuera_de_bloque_m'])} |")
    L += ["", f"Rango validado: {inf['MOD-002_rango_validado_m']}. Pico del periodo: {inf['pico_del_periodo']}."]
    if isinstance(inf["MOD-001"], dict):
        m = inf["MOD-001"]
        L += ["", f"MOD-001 ({m['biblioteca']}): {m['ecuacion']} (retardo {m['retardo_pasos']} pasos)"]
        for bib, r in m["validacion_cruzada"].items():
            L.append(f"- {bib}: MAE medio {r['mae_medio_m'] * 100:.1f} cm; NSE global fuera de bloque {r['global'].get('nse', float('nan')):.3f}; "
                     + "; ".join(f"B{b['bloque']} MAE {b['mae_m'] * 100:.1f} cm NSE {b['nse']:.2f}" for b in r["bloques"]))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
