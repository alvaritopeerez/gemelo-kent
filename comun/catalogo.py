"""Lectura del catálogo de tags y traducción entre tag y tema MQTT."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

RAIZ = Path(os.environ.get("GEMELO_RAIZ", Path(__file__).resolve().parent.parent))
PREFIJO = os.environ.get("MQTT_PREFIJO", "kendal")


@lru_cache(maxsize=1)
def catalogo() -> dict:
    with open(RAIZ / "config" / "catalogo_tags.json", encoding="utf-8") as f:
        datos = json.load(f)
    return {t["tag"]: t for t in datos["tags"]}


def tags_de_sistema(sistema: str) -> list[dict]:
    return [t for t in catalogo().values() if t["origen"]["sistema"] == sistema]


def tema(tag: str) -> str:
    """KENT_VB.level -> kendal/KENT_VB/level
    GD.KENT.recommendation.feedback -> kendal/GD/KENT/recommendation/feedback"""
    return PREFIJO + "/" + tag.replace(".", "/")


def tag_de_tema(t: str) -> str:
    partes = t.split("/")
    if partes and partes[0] == PREFIJO:
        partes = partes[1:]
    return ".".join(partes)


def ahora_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def mensaje(tag: str, v, q: int, k: int, ts: str, **extra) -> dict:
    """Mensaje de cambio de valor, con el formato de la tabla 4.6 de la guía."""
    cuerpo = {"t": tag, "v": v, "q": q, "k": k, "ts": ts, "ts_rx": ahora_iso()}
    cuerpo.update(extra)
    return {"type": "tag", "body": cuerpo}


def parsear_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))
