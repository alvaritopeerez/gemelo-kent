"""Coherencia entre catálogo de tags, maqueta y glTF (REQ-0016, REQ-0024, REQ-0025)."""
import json
import re
from pathlib import Path

from comun.catalogo import catalogo, tag_de_tema, tema

RAIZ = Path(__file__).resolve().parent.parent
ESTRUCTURA = json.loads((RAIZ / "maqueta" / "estructura.json").read_text(encoding="utf-8"))
IDS = {e["id"] for e in ESTRUCTURA["elementos"]}
PATRON = re.compile(r"^(GD\.)?[A-Z0-9_]+\.[a-z0-9_]+(\.[a-z0-9_]+)?$")


def test_nomenclatura_de_tags():
    for t in catalogo():
        assert PATRON.match(t), t


def test_cada_tag_apunta_a_un_elemento_de_la_maqueta():
    for t, d in catalogo().items():
        assert d["elemento"] in IDS, (t, d["elemento"])


def test_cada_tag_de_la_maqueta_esta_en_el_catalogo():
    for e in ESTRUCTURA["elementos"]:
        for t in e.get("tags", []):
            assert t in catalogo(), (e["id"], t)


def test_identificadores_unicos_y_padres_existentes():
    ids = [e["id"] for e in ESTRUCTURA["elementos"]]
    assert len(ids) == len(set(ids))
    for e in ESTRUCTURA["elementos"]:
        assert e["padre"] is None or e["padre"] in IDS


def test_tema_ida_y_vuelta():
    for t in catalogo():
        assert tag_de_tema(tema(t)) == t


def test_gltf_vinculado_a_la_estructura():
    g = json.loads((RAIZ / "maqueta" / "kent.gltf").read_text(encoding="utf-8"))
    nodos = {n["name"]: n for n in g["nodes"]}
    for e in ESTRUCTURA["elementos"]:
        if "lat" in e:
            assert e["id"] in nodos, e["id"]
            assert nodos[e["id"]]["extras"]["tags"] == e.get("tags", [])
    assert g["asset"]["version"] == "2.0"
