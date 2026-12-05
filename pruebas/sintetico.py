"""Datos SINTÉTICOS para las pruebas automatizadas. No se usan para calibrar
ni para validar el gemelo: solo comprueban que el código hace lo que debe.

Genera lluvia a rachas, tres subcuencas como depósitos lineales y un
tránsito con retardo hasta Victoria Bridge, y lo escribe con el mismo
formato que devuelve la API de la Environment Agency."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd


def generar(dias: int = 28, semilla: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)
    n = dias * 96
    t = pd.date_range("2026-11-01", periods=n, freq="15min", tz="UTC")
    p = np.zeros(n)
    i = 0
    while i < n:
        i += rng.integers(40, 300)
        dur = rng.integers(8, 40)
        p[i:i + dur] = rng.gamma(1.5, 0.8, size=len(p[i:i + dur]))
        i += dur
    def deposito(p, k, a, base, ret):
        s = np.zeros(n)
        for j in range(1, n):
            s[j] = s[j - 1] + (p[j - ret] if j >= ret else 0) - s[j - 1] / k
        return base + a * s ** 0.8
    bow = deposito(p, 30, 0.035, 0.27, 6)
    spr = deposito(p, 20, 0.025, 0.30, 4)
    mnt = deposito(p, 25, 0.030, 0.48, 5)
    vb = 1.25 + 0.55 * (np.roll(bow, 4) - 0.27) + 0.4 * (np.roll(spr, 3) - 0.30) + 0.45 * (np.roll(mnt, 2) - 0.48)
    vb[:4] = vb[4]
    ruido = lambda x: x + rng.normal(0, 0.002, n)  # noqa: E731
    return pd.DataFrame({"VB": ruido(vb), "BOW": ruido(bow), "SPR": ruido(spr), "MNT": ruido(mnt),
                         "P1": p * rng.uniform(0.8, 1.2, n), "P2": p, "P3": p * 1.3}, index=t)


MEDIDAS = {"VB": "730506-level-stage-i-15_min-m", "BOW": "730120-level-stage-i-15_min-m",
           "SPR": "730203-level-stage-i-15_min-m", "MNT": "730404-level-stage-i-15_min-m",
           "P1": "584772-rainfall-tipping_bucket_raingauge-t-15_min-mm",
           "P2": "585512-rainfall-tipping_bucket_raingauge-t-15_min-mm",
           "P3": "585022-rainfall-tipping_bucket_raingauge-t-15_min-mm"}


def escribir_lago(df: pd.DataFrame, carpeta: Path):
    d = carpeta / "raw" / "ea" / "readings" / "2026-11-29"
    d.mkdir(parents=True, exist_ok=True)
    for col, m in MEDIDAS.items():
        items = [{"dateTime": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "measure": f"http://environment.data.gov.uk/flood-monitoring/id/measures/{m}",
                  "value": round(float(v), 3)} for ts, v in df[col].items()]
        (d / f"000000_{m}.json").write_text(json.dumps({"items": items}), encoding="utf-8")


if __name__ == "__main__":
    import sys
    escribir_lago(generar(), Path(sys.argv[1]))
