"""Calibración y validación con el histórico de 15 min de la EA (versión 2.0).

La versión 1.1 se calibró con las cuatro semanas que guarda la API de
tiempo real. Esta usa las series validadas de la Hydrology API desde 2010
(datos_historicos/, ver scripts/descargar_historico.py): dieciséis inviernos,
con la tormenta Desmond (3,86 m, 5/12/2015) dentro.

La estructura de los modelos es la de la versión 1.1, fijada antes de ver
estos datos. Lo que cambia es con qué se calibran y cómo se validan:

  * Validación cruzada por año hidrológico (octubre a septiembre): cada año
    se predice con un modelo calibrado con los demás. Ningún año, tampoco el
    de Desmond, se predice con un modelo que lo haya visto.
  * σ de la previsión por tramos de nivel, porque el error crece con el nivel.
  * MOD-003 se evalúa como lo usaría el técnico: se reproduce la decisión
    cada 15 min durante los dieciséis años con las previsiones fuera de año y
    se cuentan avisos acertados, falsas alarmas y minutos de anticipación.
  * MOD-001 compara tres bibliotecas de SINDy, también año a año.

Uso: python modelos/calibrar_historico.py [--version 2.0]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from modelos import nucleo as N  # noqa: E402

HIST = RAIZ / "datos_historicos"
REPO = RAIZ / "modelos" / "repositorio"
RES = RAIZ / "modelos" / "resultados"
SERIES = {"VB": "730506_nivel", "BOW": "730120_nivel", "SPR": "730203_nivel", "MNT": "730404_nivel",
          "P1": "584772_lluvia", "P2": "585512_lluvia"}
CALIDAD_VALIDA = {"Good", "Estimated", "Unchecked"}   # Suspect y Missing no entran (equivale a K≠0 / Q=1)
TRAMOS_NIVEL = [0.0, 1.4, 1.8, 2.3, 9.9]               # σ por tramos de nivel de Victoria Bridge
SUBIDA = 0.03                                          # m en la hora previa para considerar «subida»


def cargar() -> tuple[pd.DataFrame, dict]:
    cols, calidad = {}, {}
    for corto, fich in SERIES.items():
        d = pd.read_csv(HIST / f"{fich}.csv.gz")
        calidad[corto] = d["quality"].value_counts().to_dict()
        d = d[d["quality"].isin(CALIDAD_VALIDA)].dropna(subset=["value"])
        t = pd.to_datetime(d["dateTime"], utc=True).dt.floor("15min")
        cols[corto] = pd.Series(d["value"].to_numpy(float), index=t).groupby(level=0).mean()
    df = pd.DataFrame(cols).asfreq("15min")
    for c in ("VB", "BOW", "SPR", "MNT"):
        df[c] = df[c].interpolate(limit=4, limit_area="inside")
    df["P"] = df[["P1", "P2"]].mean(axis=1, skipna=True)
    df = df.drop(columns=["P1", "P2"])
    df = df.loc[df["VB"].first_valid_index():df["VB"].last_valid_index()]
    return df, calidad


def anio_hidrologico(idx: pd.DatetimeIndex) -> np.ndarray:
    return np.where(idx.month >= 10, idx.year, idx.year - 1)


def cv_por_anio(df: pd.DataFrame, ups: list[str], h: int) -> tuple[pd.Series, list[dict]]:
    """Predicción fuera de año: cada año hidrológico con un modelo de los demás."""
    anio = anio_hidrologico(df.index)
    oof = pd.Series(np.nan, index=df.index)
    filas = []
    for a in sorted(set(anio)):
        dentro = anio == a
        if df.loc[dentro, "VB"].notna().sum() < 2000:
            continue
        m = N.ajustar_arx(df.loc[~dentro], h, ups)
        X = N.matriz_arx(df.loc[dentro], ups)
        oof.loc[dentro] = m.predecir(X)
        sub = df.loc[dentro]
        obs = sub["VB"].shift(-h)
        sube = (sub["VB"].diff(4) >= SUBIDA)
        filas.append({"anio": f"{a}/{str(a + 1)[2:]}", "max_m": float(sub["VB"].max()),
                      "todo": N.metricas(obs, oof.loc[dentro], sub["VB"]),
                      "subida": N.metricas(obs.where(sube), oof.loc[dentro], sub["VB"])})
    return oof, filas


def sigma_por_tramos(df: pd.DataFrame, oof: pd.Series, h: int) -> list[dict]:
    obs = df["VB"].shift(-h)
    sube = df["VB"].diff(4) >= SUBIDA
    err = (oof - obs)[sube]
    nivel = df["VB"][sube]
    out = []
    for lo, hi in zip(TRAMOS_NIVEL[:-1], TRAMOS_NIVEL[1:]):
        e = err[(nivel >= lo) & (nivel < hi)].dropna()
        out.append({"desde_m": lo, "hasta_m": hi, "n": int(len(e)),
                    "sigma_m": float(np.sqrt(np.mean(e ** 2))) if len(e) >= 30 else None})
    # Si un tramo alto tiene pocos datos, hereda la σ del anterior (nunca una menor).
    previa = 0.0
    for t in out:
        t["sigma_m"] = max(t["sigma_m"] or previa, previa)
        previa = t["sigma_m"]
    return out


def sigma_de(tramos: list[dict], nivel: float) -> float:
    for t in tramos:
        if t["desde_m"] <= nivel < t["hasta_m"]:
            return t["sigma_m"]
    return tramos[-1]["sigma_m"]


def evaluar_decision(df: pd.DataFrame, p1: pd.Series, p2: pd.Series, t1: list[dict], t2: list[dict]) -> dict:
    """Reproduce MOD-003 cada 15 min con las previsiones fuera de año. No hay
    previsión de lluvia histórica, así que esa regla de VIGILANCIA no actúa:
    el resultado es conservador."""
    vb = df["VB"].to_numpy(float)
    sub1 = df["VB"].diff(4).to_numpy(float)
    a1, a2 = p1.to_numpy(float), p2.to_numpy(float)
    estado = np.full(len(df), -1)
    pub, racha = None, 0
    for i in range(len(df)):
        if np.isnan(vb[i]) or np.isnan(a1[i]) or np.isnan(a2[i]):
            continue
        d = N.decidir(vb[i], 0.0 if np.isnan(sub1[i]) else sub1[i], a1[i], a2[i],
                      sigma_de(t1, vb[i]), sigma_de(t2, vb[i]), None, "completo")
        e, racha = N.confirmar_bajada(pub, d["estado"], racha)
        estado[i] = pub = e
    est = pd.Series(estado, index=df.index)

    eventos = []
    for umbral, nivel_estado, nombre in ((N.UMBRAL_AVISO, 2, "AVISO"), (N.UMBRAL_ALERTA, 3, "ALERTA")):
        cruza = (df["VB"] >= umbral) & (df["VB"].shift(1) < umbral)
        ultimo = None
        for t in df.index[cruza]:
            if ultimo is not None and t - ultimo < pd.Timedelta(hours=24):
                continue  # mismo episodio
            ultimo = t
            ventana = est.loc[t - pd.Timedelta(hours=12):t]
            antes = ventana[ventana >= nivel_estado]
            anticip = (t - antes.index[0]).total_seconds() / 60 if len(antes) else None
            vig = ventana[ventana >= 1]
            eventos.append({"umbral": nombre, "cruce": str(t), "pico_m": float(df["VB"].loc[t:t + pd.Timedelta(hours=24)].max()),
                            "anticipacion_min": anticip,
                            "vigilancia_antes_min": (t - vig.index[0]).total_seconds() / 60 if len(vig) else None})

    # Falsas alarmas: episodios de AVISO o más en los que el nivel no llega a 2,0 m
    # ni en el episodio ni en las 6 h siguientes.
    alto = (est >= 2).astype(int)
    inicios = est.index[(alto.diff() == 1)]
    falsas, ultimo = [], None
    for t in inicios:
        if ultimo is not None and t - ultimo < pd.Timedelta(hours=24):
            continue  # mismo episodio: el aviso se reactivó en la misma borrasca
        ultimo = t
        fin = alto.loc[t:]
        fin_t = fin[fin == 0].index[0] if (fin == 0).any() else est.index[-1]
        mx = float(df["VB"].loc[t:fin_t + pd.Timedelta(hours=6)].max())
        if mx < N.UMBRAL_AVISO:
            falsas.append({"inicio": str(t), "max_m": mx})
    anios = (df.index[-1] - df.index[0]).days / 365.25
    av = [e for e in eventos if e["umbral"] == "AVISO"]
    al = [e for e in eventos if e["umbral"] == "ALERTA"]

    def resumen(lista):
        ant = [e["anticipacion_min"] for e in lista if e["anticipacion_min"] is not None]
        return {"eventos": len(lista), "con_antelacion": int(sum(1 for a in ant if a > 0)),
                "anticipacion_mediana_min": float(np.median(ant)) if ant else None,
                "anticipacion_minima_min": float(np.min(ant)) if ant else None}
    cerca = [f for f in falsas if f["max_m"] >= 1.9]
    return {"anios": round(anios, 1), "AVISO": resumen(av), "ALERTA": resumen(al),
            "falsas_alarmas": len(falsas), "falsas_alarmas_por_anio": round(len(falsas) / anios, 2),
            "falsas_que_se_quedaron_a_menos_de_10_cm": len(cerca),
            "falsas_por_debajo_de_1_9_m": len(falsas) - len(cerca),
            "eventos": eventos, "falsas": falsas[:50], "_estado": est}


def cv_sindy_anual(df: pd.DataFrame, bib: str) -> dict:
    """MOD-001 por año: calibración con los demás años y simulación libre mes a mes."""
    anio = anio_hidrologico(df.index)
    nse = []
    for a in sorted(set(anio)):
        dentro = anio == a
        h, p = df["MNT"], df["P"].fillna(0)
        if h[dentro].notna().sum() < 2000:
            continue
        params = N.ajustar_sindy(h[~dentro], p[~dentro], nombre_bib=bib)
        sub = df.loc[dentro]
        for _, mes in sub.groupby([sub.index.year, sub.index.month]):
            if mes["MNT"].notna().sum() < 2000 or mes["MNT"].isna().iloc[0]:
                continue
            sim = N.simular_sindy_serie(params, mes["MNT"].interpolate(limit_direction="both"), mes["P"].fillna(0))
            m = N.metricas(mes["MNT"].to_numpy(), sim.to_numpy())
            if m.get("n", 0) > 0 and mes["MNT"].max() - mes["MNT"].min() > 0.3:   # meses con alguna crecida
                nse.append(m["nse"])
    nse = np.array(nse)
    return {"meses_con_crecida": int(len(nse)), "nse_mediana": float(np.median(nse)) if len(nse) else None,
            "pct_meses_nse_mayor_05": float(np.mean(nse > 0.5) * 100) if len(nse) else None}


def figuras(df, p1, est, eventos):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rutas = []
    # Desmond
    t0, t1 = pd.Timestamp("2015-12-04 06:00", tz="UTC"), pd.Timestamp("2015-12-07 00:00", tz="UTC")
    s = df.loc[t0:t1]
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot(s.index, s["VB"], color="#1f2a44", lw=1.8, label="Medido en Victoria Bridge")
    ax.plot(s.index + pd.Timedelta(hours=1), p1.loc[t0:t1], color="#d9822b", lw=1.4, label="Previsto 1 h antes (modelo sin ese año)")
    ax.axhline(N.UMBRAL_AVISO, color="#c9a227", ls="--", lw=1); ax.axhline(N.UMBRAL_ALERTA, color="#b23b3b", ls="--", lw=1)
    e = est.loc[t0:t1]
    for nivel, color in ((2, "#c9a227"), (3, "#b23b3b")):
        ini = e[e >= nivel]
        if len(ini):
            ax.axvline(ini.index[0], color=color, lw=1, alpha=.6)
    ax.set_ylabel("Nivel (m)"); ax.legend(loc="upper left", fontsize=8); ax.grid(alpha=.3)
    ax.set_title("Tormenta Desmond, 4-6/12/2015: previsión a 1 h fuera de año y paso a AVISO y ALERTA", fontsize=10)
    fig.autofmt_xdate(); fig.tight_layout()
    r = RES / "fig_v2_desmond.png"; fig.savefig(r, dpi=150); plt.close(fig); rutas.append(str(r.relative_to(RAIZ)))
    # Anticipación por evento: histograma. Los eventos en los que el gemelo ya estaba en AVISO
    # por una crecida anterior (ventana de 12 h llena) se cuentan aparte.
    av = [x for x in eventos if x["umbral"] == "AVISO"]
    seguidos = [x for x in av if (x["anticipacion_min"] or 0) >= 720]
    fallos = [x for x in av if not x["anticipacion_min"]]
    ys = [x["anticipacion_min"] for x in av if x["anticipacion_min"] and x["anticipacion_min"] < 720]
    fig, ax = plt.subplots(figsize=(9, 3.4))
    ax.hist(ys, bins=range(0, int(max(ys)) + 30, 15), color="#2e7d5b", edgecolor="white")
    ax.axvline(float(np.median(ys)), color="#1f2a44", ls="--", lw=1)
    ax.set_xlabel("Minutos de AVISO antes de cruzar 2,0 m"); ax.set_ylabel("Crecidas")
    ax.set_title(f"{len(av)} crecidas por encima de 2,0 m (2010-2026): {len(ys)} con aviso previo (mediana {np.median(ys):.0f} min), "
                 f"{len(seguidos)} ya en AVISO, {len(fallos)} sin aviso", fontsize=9)
    ax.grid(alpha=.3, axis="y")
    fig.tight_layout(); r = RES / "fig_v2_anticipacion.png"; fig.savefig(r, dpi=150); plt.close(fig); rutas.append(str(r.relative_to(RAIZ)))
    return rutas


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="2.0")
    a = ap.parse_args()
    df, calidad = cargar()
    cob = {c: float(df[c].notna().mean()) for c in df.columns}
    print("Periodo", df.index[0], df.index[-1], len(df), "pasos; cobertura", {k: f"{v:.0%}" for k, v in cob.items()}, flush=True)
    ups = list(N.AGUAS_ARRIBA)
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    res, oof, finales, tramos = {}, {}, {"completo": {}, "reducido": {}}, {}
    for var, u in (("completo", ups), ("reducido", [])):
        res[var] = {}
        for h in (4, 8):
            o, filas = cv_por_anio(df, u, h)
            obs = df["VB"].shift(-h)
            sube = df["VB"].diff(4) >= SUBIDA
            alto = sube & (df["VB"] >= 1.6)
            glob = {"todo": N.metricas(obs, o, df["VB"]), "subida": N.metricas(obs.where(sube), o, df["VB"]),
                    "subida_alta": N.metricas(obs.where(alto), o, df["VB"])}
            t = sigma_por_tramos(df, o, h)
            res[var][f"{h // 4}h"] = {"global": glob, "por_anio": filas, "sigma_por_tramos": t}
            m = N.ajustar_arx(df, h, u)
            m.sigma = glob["subida"]["rmse_m"]
            d = m.a_dict()
            d["sigma_por_tramos"] = t
            finales[var][h] = d
            oof[(var, h)] = o
            tramos[(var, h)] = t
            print(var, h, "subida", round(glob["subida"]["rmse_m"] * 100, 1), "cm; persistencia",
                  round(glob["subida"]["rmse_persistencia_m"] * 100, 1), "cm; alto", round(glob["subida_alta"]["rmse_m"] * 100, 1), flush=True)

    t0, t1 = pd.Timestamp("2015-12-05 00:00", tz="UTC"), pd.Timestamp("2015-12-06 06:00", tz="UTC")
    for h in (4, 8):
        o = oof[("completo", h)].loc[t0:t1]
        obs = df["VB"].shift(-h).loc[t0:t1]
        sube = (df["VB"].diff(4) >= SUBIDA).loc[t0:t1]
        res["completo"][f"{h // 4}h"]["desmond"] = {"subida": N.metricas(obs.where(sube), o, df["VB"].loc[t0:t1]),
                                                     "pico_previsto_m": float(o.max()), "pico_medido_m": float(df["VB"].loc[t0:t1].max())}
    dec = evaluar_decision(df, oof[("completo", 4)], oof[("completo", 8)], tramos[("completo", 4)], tramos[("completo", 8)])
    est = dec.pop("_estado")
    print("Decisión:", {k: v for k, v in dec.items() if k not in ("eventos", "falsas")}, flush=True)

    sindy = {b: cv_sindy_anual(df, b) for b in ("lineal", "completa")}
    elegida = max(sindy, key=lambda b: sindy[b]["nse_mediana"] or -9)
    params = N.ajustar_sindy(df["MNT"], df["P"].fillna(0), nombre_bib=elegida)
    print("MOD-001", sindy, "elegida", elegida, params["ecuacion"], flush=True)

    periodo = {"inicio": str(df.index[0]), "fin": str(df.index[-1]), "pasos": int(len(df)),
               "anios_hidrologicos": len(res["completo"]["1h"]["por_anio"]), "fuente": "EA Hydrology API (series qualified) desde 2010"}
    rango = [float(df["VB"].min()), float(df["VB"].max())]
    REPO.mkdir(parents=True, exist_ok=True)
    mod002 = {"id": "MOD-002", "version": a.version, "fecha_calibracion": ahora, "fuente_datos": "historico_ea", "periodo": periodo,
              "entradas_aguas_arriba": ups, "estructura": "la de la v1.1: cambio de nivel; aguas arriba solo por sus cambios; ridge α=10",
              "variantes": {var: {str(h): m for h, m in d.items()} for var, d in finales.items()},
              "validacion": "cruzada por año hidrológico", "rango_validado_m": rango, "rango_nominal_m": [1.032, 2.0]}
    (REPO / f"MOD-002_v{a.version}.json").write_text(json.dumps(mod002, indent=1, ensure_ascii=False), encoding="utf-8")
    mod001 = {"id": "MOD-001", "version": a.version, "fecha_calibracion": ahora, "fuente_datos": "historico_ea", "periodo": periodo,
              "parametros": params, "biblioteca_elegida": elegida, "validacion": sindy,
              "rango_validado_m": [float(df["MNT"].min()), float(df["MNT"].max())], "rango_nominal_m": [0.18, 1.2]}
    (REPO / f"MOD-001_v{a.version}.json").write_text(json.dumps(mod001, indent=1, ensure_ascii=False), encoding="utf-8")

    rutas = figuras(df, oof[("completo", 4)], est, dec["eventos"])
    informe = {"fecha": ahora, "version": a.version, "periodo": periodo, "cobertura": cob, "calidad_origen": calidad,
               "MOD-002": res, "MOD-002_rango_validado_m": rango, "MOD-003": dec,
               "MOD-001": {"comparacion": sindy, "elegida": elegida, "ecuacion": params["ecuacion"], "retardo_pasos": params["retardo_pasos"]},
               "figuras": rutas}
    (RES / "informe_historico.json").write_text(json.dumps(informe, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print("informe en", RES / "informe_historico.json")


if __name__ == "__main__":
    main()
