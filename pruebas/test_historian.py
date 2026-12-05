from historian.historian import a_linea, linea_prevision


def test_linea_con_vqk_y_marca_temporal():
    l = a_linea({"t": "KENT_VB.level", "v": 1.385, "q": 0, "k": 0, "ts": "2026-12-05T18:30:00Z", "fuente": "EA"})
    assert l == "senal,tag=KENT_VB.level,fuente=EA,ensayo=false q=0i,k=0i,v=1.385 1796495400000"


def test_cadena_escapada_y_ensayo():
    l = a_linea({"t": "GD.KENT.recommendation", "v": 'texto "con" comillas', "q": 0, "k": 0,
                 "ts": "2026-12-05T18:30:00Z", "ensayo": True})
    assert 's="texto \\"con\\" comillas"' in l and "ensayo=true" in l


def test_prevision_en_instante_objetivo():
    l = linea_prevision({"t": "GD.KENT_VB.level_pred_2h", "v": 1.5, "objetivo": "2026-12-05 20:30:00+00:00",
                         "intervalo90": [1.4, 1.6], "variante": "completo"})
    assert l.startswith("prevision,tag=GD.KENT_VB.level_pred_2h,horizonte=2h") and l.endswith("1796502600000")
