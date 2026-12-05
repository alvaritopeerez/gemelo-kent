"""Validación en operación de MOD-002: compara las previsiones que el gemelo
publicó en vivo con lo que después se midió. Son datos posteriores a la
calibración y, por tanto, la prueba más independiente posible.

Uso (dentro del contenedor de modelos):
    python modelos/validar_operacion.py --desde 2026-12-05T21:00:00Z
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from comun.infra import Influx  # noqa: E402
from modelos import nucleo as N  # noqa: E402

RES = RAIZ / "modelos" / "resultados"


def serie(filas, campo="v"):
    if not filas:
        return pd.Series(dtype=float)
    df = pd.DataFrame(filas)
    df["time"] = pd.to_datetime(df["time"], unit="ms", utc=True).dt.round("15min")
    return df.groupby("time")[campo].mean()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desde", required=True, help="instante UTC desde el que el modelo vigente está desplegado")
    a = ap.parse_args()
    inf = Influx()
    obs = serie(inf.consultar(f"SELECT v FROM senal WHERE \"tag\"='KENT_VB.level' AND q=0 AND ensayo='false' AND time >= '{a.desde}'"))
    salida = {"desde": a.desde, "fecha": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "horizontes": {}}
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(9, 3.2))
    ax.plot(obs.index, obs, color="k", lw=1.1, label="medido")
    for h, col in (("1h", "#c55a11"), ("2h", "#2e75b6")):
        pred = serie(inf.consultar(f"SELECT v FROM prevision WHERE horizonte='{h}' AND time >= '{a.desde}'"))
        pasos = 4 if h == "1h" else 8
        juntos = pd.DataFrame({"obs": obs, "pred": pred, "pers": obs.shift(pasos)}).dropna()
        salida["horizontes"][h] = N.metricas(juntos["obs"].to_numpy(), juntos["pred"].to_numpy(), juntos["pers"].to_numpy())
        ax.plot(pred.index, pred, color=col, lw=0.9, label=f"previsto en vivo a {h}")
    ax.set_ylabel("nivel en Victoria Bridge (m)")
    ax.set_title(f"Validación en operación desde {a.desde}", fontsize=9)
    ax.legend(fontsize=8)
    fig.tight_layout()
    RES.mkdir(parents=True, exist_ok=True)
    fig.savefig(RES / "fig_validacion_operacion.png", dpi=150)
    (RES / "validacion_operacion.json").write_text(json.dumps(salida, indent=1, default=str), encoding="utf-8")
    for h, m in salida["horizontes"].items():
        if m.get("n"):
            print(f"{h}: n={m['n']} RMSE {m['rmse_m'] * 100:.1f} cm (persistencia {m['rmse_persistencia_m'] * 100:.1f} cm), "
                  f"habilidad {m['habilidad_vs_persistencia']:.2f}")
        else:
            print(f"{h}: aún no hay pares previsto-medido")


if __name__ == "__main__":
    main()
