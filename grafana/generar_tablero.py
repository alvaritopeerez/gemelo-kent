"""Genera grafana/dashboards/kent.json (cuadro de mando del gemelo) y su
variante para el entorno de ensayo, grafana/dashboards_ensayo/kent.json.
Se guardan generados en el repositorio; este script sirve para rehacerlos.

El ensayo reproduce la crecida del 30/11 con sus marcas de tiempo reales,
así que su tablero mira a ese día y no a «las últimas 48 h». Solo la salud
del gemelo, que son latidos de ahora, se consulta en los últimos 5 minutos."""
import json
from pathlib import Path

DS = {"type": "influxdb", "uid": "historian-kent"}


def q(ref, consulta, alias):
    return {"refId": ref, "datasource": DS, "rawQuery": True, "query": consulta, "resultFormat": "time_series", "alias": alias}


def serie(tag, extra=""):
    return (f"SELECT mean(\"v\") FROM \"senal\" WHERE \"tag\"='{tag}' AND \"q\"=0 {extra} AND $timeFilter "
            "GROUP BY time(15m) fill(none)")


def panel(pid, titulo, tipo, x, y, w, h, objetivos, **kw):
    p = {"id": pid, "title": titulo, "type": tipo, "datasource": DS, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": objetivos}
    p.update(kw)
    return p


umbrales = {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 2.0},
                                            {"color": "red", "value": 2.66}]}
paneles = [
    panel(1, "Estado hidrológico", "stat", 0, 0, 5, 5,
          [q("A", "SELECT last(\"v\") FROM \"senal\" WHERE \"tag\"='GD.KENT.state' AND $timeFilter", "estado")],
          fieldConfig={"defaults": {"mappings": [{"type": "value", "options": {
              "0": {"text": "NORMAL", "color": "green"}, "1": {"text": "VIGILANCIA", "color": "yellow"},
              "2": {"text": "AVISO", "color": "orange"}, "3": {"text": "ALERTA", "color": "red"}}}],
              "color": {"mode": "fixed"}}}, options={"colorMode": "background", "graphMode": "none"}),
    panel(2, "Nivel medido en Victoria Bridge", "stat", 5, 0, 5, 5,
          [q("A", serie("KENT_VB.level"), "medido")],
          fieldConfig={"defaults": {"unit": "lengthm", "decimals": 2, "thresholds": umbrales, "color": {"mode": "thresholds"}}},
          options={"colorMode": "value", "graphMode": "area"}),
    panel(3, "Probabilidad de superar 2,0 m en 2 h", "gauge", 10, 0, 5, 5,
          [q("A", "SELECT last(\"v\") FROM \"senal\" WHERE \"tag\"='GD.KENT_VB.p_aviso_2h' AND $timeFilter", "p")],
          fieldConfig={"defaults": {"unit": "percentunit", "min": 0, "max": 1, "thresholds": {"mode": "absolute", "steps": [
              {"color": "green", "value": None}, {"color": "yellow", "value": 0.1}, {"color": "orange", "value": 0.5}]}}}),
    panel(4, "Salud del gemelo (1 = latido recibido)", "stat", 15, 0, 9, 5,
          [q("A", "SELECT last(\"vivo\") FROM \"salud\" WHERE $timeFilter GROUP BY \"servicio\"", "$tag_servicio")],
          fieldConfig={"defaults": {"thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None},
                                                                                 {"color": "green", "value": 1}]},
                                    "color": {"mode": "thresholds"}}},
          options={"colorMode": "background", "graphMode": "none", "textMode": "name"}),
    panel(5, "Victoria Bridge: medido frente a previsto (las previsiones se dibujan en el instante al que se refieren)",
          "timeseries", 0, 5, 24, 10,
          [q("A", serie("KENT_VB.level"), "medido"),
           q("B", "SELECT mean(\"v\") FROM \"prevision\" WHERE \"horizonte\"='1h' AND $timeFilter GROUP BY time(15m) fill(none)", "previsto a 1 h"),
           q("C", "SELECT mean(\"v\") FROM \"prevision\" WHERE \"horizonte\"='2h' AND $timeFilter GROUP BY time(15m) fill(none)", "previsto a 2 h"),
           q("D", "SELECT mean(\"hi90\") FROM \"prevision\" WHERE \"horizonte\"='2h' AND $timeFilter GROUP BY time(15m) fill(none)", "2 h, límite superior 90 %")],
          fieldConfig={"defaults": {"unit": "lengthm", "decimals": 2, "custom": {"lineWidth": 2},
                                    "thresholds": umbrales},
                       "overrides": [{"matcher": {"id": "byName", "options": "medido"},
                                      "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": "#1f4e79"}}]},
                                     {"matcher": {"id": "byRegexp", "options": ".*90 %"},
                                      "properties": [{"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [4, 4]}}]}]},
          options={"legend": {"displayMode": "list", "placement": "bottom"}}),
    panel(6, "Niveles aguas arriba", "timeseries", 0, 15, 12, 8,
          [q("A", serie("KENT_BOW.level"), "Kent en Bowston"), q("B", serie("SPRINT_SM.level"), "Sprint en Sprint Mill"),
           q("C", serie("MINT_MB.level"), "Mint en Mint Bridge")],
          fieldConfig={"defaults": {"unit": "lengthm", "decimals": 2}}),
    panel(7, "Lluvia por pluviómetro (mm cada 15 min)", "timeseries", 12, 15, 12, 8,
          [q("A", serie("PLU_584772.rainfall"), "584772 este"), q("B", serie("PLU_585512.rainfall"), "585512 norte"),
           q("C", serie("PLU_585022.rainfall"), "585022 alto Kent")],
          fieldConfig={"defaults": {"unit": "lengthmm", "custom": {"drawStyle": "bars", "fillOpacity": 60}}}),
    panel(8, "Calidad del dato: última muestra de cada señal", "table", 0, 23, 14, 9,
          [{"refId": "A", "datasource": DS, "rawQuery": True, "resultFormat": "table",
            "query": "SELECT last(\"v\") AS v, last(\"q\") AS q, last(\"k\") AS k FROM \"senal\" WHERE \"fuente\"='EA' AND $timeFilter GROUP BY \"tag\""}],
          fieldConfig={"defaults": {}, "overrides": [
              {"matcher": {"id": "byName", "options": "q"}, "properties": [{"id": "custom.cellOptions", "value": {"type": "color-background"}},
                {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1}]}}]},
              {"matcher": {"id": "byName", "options": "k"}, "properties": [{"id": "custom.cellOptions", "value": {"type": "color-background"}},
                {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 1}]}}]}]}),
    panel(9, "Muestras con K distinto de 0 (por hora)", "timeseries", 14, 23, 10, 9,
          [q("A", "SELECT count(\"v\") FROM \"senal\" WHERE \"k\" > 0 AND \"fuente\"='EA' AND $timeFilter GROUP BY time(1h), \"tag\" fill(0)", "$tag_tag")],
          fieldConfig={"defaults": {"custom": {"drawStyle": "bars"}}}),
]
tablero = {"uid": "kent", "title": "Gemelo digital · río Kent en Kendal", "tags": ["gemelo", "kent"], "timezone": "utc",
           "refresh": "1m", "schemaVersion": 39, "time": {"from": "now-2d", "to": "now+2h"}, "panels": paneles,
           "description": "Cuadro de mando del gemelo. Fuente: Environment Agency (OGL v3) y Open-Meteo."}
Path(__file__).with_name("dashboards").joinpath("kent.json").write_text(json.dumps(tablero, indent=1, ensure_ascii=False), encoding="utf-8")

ensayo = json.loads(json.dumps(tablero))
ensayo.update({"uid": "kent-ensayo", "title": "Gemelo digital · río Kent · ENSAYO (crecida del 30/11)", "refresh": "5s",
               "time": {"from": "2026-11-30T04:00:00.000Z", "to": "2026-12-01T06:00:00.000Z"}})
# Grafana no aplica el «tiempo relativo» de un panel cuando el tablero tiene un rango absoluto,
# así que la salud lleva su propio filtro de tiempo en la consulta: latidos de los últimos 5 minutos.
for pnl in ensayo["panels"]:
    if pnl["id"] == 4:
        for t in pnl["targets"]:
            t["query"] = t["query"].replace("$timeFilter", "time > now() - 5m")
carpeta = Path(__file__).with_name("dashboards_ensayo")
carpeta.mkdir(exist_ok=True)
carpeta.joinpath("kent.json").write_text(json.dumps(ensayo, indent=1, ensure_ascii=False), encoding="utf-8")
print("ok")
