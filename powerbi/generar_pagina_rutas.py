"""Genera la página "Resumen Rutas" (formato PBIR) en el proyecto Dashboard Logistica Uru.

Uso:  python generar_pagina_rutas.py "<carpeta>/Dashboard Logistica Uru.Report"
Power BI Desktop debe estar CERRADO: al guardar desde Desktop se reescribe la carpeta.
Volver a ejecutarlo reemplaza solo esta página.
"""
import json
import shutil
import sys
from pathlib import Path

PAGINA = "resumenrutas00000001"
SCHEMA_VISUAL = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.16.0/schema.json"
SCHEMA_PAGE = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.2.0/schema.json"

MORADO, VERDE, AMBAR, ROJO = "#6B5BC9", "#1E8A4C", "#E0A100", "#C0392B"
TEXTO, GRIS, FONDO = "#2B2B2B", "#6B6880", "#F0F0F0"


# ---------- ayudantes de expresiones ----------
def lit(v):
    if isinstance(v, bool):
        s = "true" if v else "false"
    elif isinstance(v, int):
        s = f"{v}L"
    elif isinstance(v, float):
        s = f"{v}D"
    else:
        s = "'" + str(v).replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": s}}}


def num(v):
    return {"expr": {"Literal": {"Value": f"{v}D"}}}


def color(hexa):
    return {"solid": {"color": lit(hexa)}}


def color_medida(medida):
    return {"solid": {"color": {"expr": {"Measure": {
        "Expression": {"SourceRef": {"Entity": "medidas"}}, "Property": medida}}}}}


def col(tabla, columna):
    return {"Column": {"Expression": {"SourceRef": {"Entity": tabla}}, "Property": columna}}


def med(medida):
    return {"Measure": {"Expression": {"SourceRef": {"Entity": "medidas"}}, "Property": medida}}


def proy(campo, nombre=None, activo=False):
    tipo = "Column" if "Column" in campo else "Measure"
    ent = campo[tipo]["Expression"]["SourceRef"]["Entity"]
    prop = campo[tipo]["Property"]
    p = {"field": campo, "queryRef": f"{ent}.{prop}", "nativeQueryRef": nombre or prop}
    if nombre:
        p["displayName"] = nombre
    if activo:
        p["active"] = True
    return p


def ref(campo):
    tipo = "Column" if "Column" in campo else "Measure"
    return f'{campo[tipo]["Expression"]["SourceRef"]["Entity"]}.{campo[tipo]["Property"]}'


def contenedor(titulo=None, fondo=True, radio=10, subtitulo=None, tam=12):
    o = {
        "background": [{"properties": {"show": lit(fondo), "color": color("#FFFFFF"), "transparency": num(0 if fondo else 100)}}],
        "border": [{"properties": {"show": lit(False), "radius": num(radio)}}],
        "dropShadow": [{"properties": {"show": lit(False)}}],
        "title": [{"properties": {"show": lit(bool(titulo))}}],
    }
    if titulo:
        o["title"][0]["properties"].update({
            "text": lit(titulo), "fontColor": color(TEXTO), "fontSize": num(tam), "bold": lit(False)})
    if subtitulo:
        o["subTitle"] = [{"properties": {"show": lit(True), "text": lit(subtitulo),
                                         "fontColor": color(GRIS), "fontSize": num(9)}}]
    return o


def filtro_categorico(nombre, campo, valores):
    tipo = "Column"
    ent = campo[tipo]["Expression"]["SourceRef"]["Entity"]
    prop = campo[tipo]["Property"]
    return {
        "name": nombre, "field": campo, "type": "Categorical",
        "filter": {"Version": 2, "From": [{"Name": "t", "Entity": ent, "Type": 0}],
                   "Where": [{"Condition": {"In": {
                       "Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "t"}}, "Property": prop}}],
                       "Values": [[{"Literal": {"Value": "'" + v + "'"}}] for v in valores]}}}]},
    }


def filtro_medida(nombre, medida, comparacion, valor):
    # ComparisonKind: 0 =, 1 >, 2 >=, 3 <, 4 <=
    return {
        "name": nombre, "field": med(medida), "type": "Advanced",
        "filter": {"Version": 2, "From": [{"Name": "m", "Entity": "medidas", "Type": 0}],
                   "Where": [{"Condition": {"Comparison": {
                       "ComparisonKind": comparacion,
                       "Left": {"Measure": {"Expression": {"SourceRef": {"Source": "m"}}, "Property": medida}},
                       "Right": {"Literal": {"Value": f"{valor}L"}}}}}]},
    }


def selector_categoria(campo, valor):
    return {"data": [{"scopeId": {"Comparison": {"ComparisonKind": 0, "Left": campo,
                                                 "Right": {"Literal": {"Value": "'" + valor + "'"}}}}}]}


TODOS = {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}

# ---------- definición de visuales ----------
visuales = []
z = [0]


def agregar(nombre, x, y, w, h, visual, filtros=None):
    z[0] += 1000
    v = {"$schema": SCHEMA_VISUAL, "name": nombre,
         "position": {"x": x, "y": y, "z": z[0], "height": h, "width": w, "tabOrder": z[0]},
         "visual": visual}
    if filtros:
        v["filterConfig"] = {"filters": filtros}
    visuales.append(v)


def forma(nombre, x, y, w, h, relleno, redondeo=0):
    agregar(nombre, x, y, w, h, {
        "visualType": "shape",
        "objects": {
            "shape": [{"properties": {"tileShape": lit("rectangleRounded" if redondeo else "rectangle"),
                                      **({"roundEdge": lit(redondeo)} if redondeo else {})}}],
            "fill": [{"properties": {"show": lit(True), "fillColor": color(relleno), "transparency": num(0)}}],
            "outline": [{"properties": {"show": lit(False)}}],
        },
        "visualContainerObjects": contenedor(fondo=False),
    })


def texto(nombre, x, y, w, h, parrafos):
    agregar(nombre, x, y, w, h, {
        "visualType": "textbox",
        "objects": {"general": [{"properties": {"paragraphs": [
            {"textRuns": [{"value": t, "textStyle": {"fontFamily": "Segoe UI", "fontSize": f"{s}pt",
                                                     "color": c, **({"fontWeight": "bold"} if b else {})}}]}
            for t, s, c, b in parrafos]}}]},
        "visualContainerObjects": contenedor(fondo=False),
    })


def segmentacion(nombre, x, y, w, h, campo, titulo, modo="Dropdown", filtros=None, unico=False, horizontal=False):
    objetos = {
        "data": [{"properties": {"mode": lit(modo)}}],
        "selection": [{"properties": {"selectAllCheckboxEnabled": lit(not unico),
                                      "strictSingleSelect": lit(unico)}}],
        "header": [{"properties": {"show": lit(bool(titulo)), "fontColor": color("#FFFFFF"),
                                   "textSize": num(9), "bold": lit(True), **({"text": lit(titulo)} if titulo else {})}}],
        "items": [{"properties": {"fontColor": color(TEXTO), "textSize": num(10), "background": color("#FFFFFF")}}],
    }
    if horizontal:
        objetos["general"] = [{"properties": {"orientation": num(1)}}]
        objetos["items"][0]["properties"]["outline"] = lit("Frame")
    agregar(nombre, x, y, w, h, {
        "visualType": "slicer",
        "query": {"queryState": {"Values": {"projections": [proy(campo, activo=True)]}}},
        "objects": objetos,
        "visualContainerObjects": contenedor(fondo=False),
        "drillFilterOtherVisuals": True,
    }, filtros)


def tarjeta(nombre, x, y, medida, etiqueta, color_valor=TEXTO):
    agregar(nombre, x, y, 234, 158, {
        "visualType": "cardVisual",
        "query": {"queryState": {"Data": {"projections": [proy(med(medida), etiqueta)]}}},
        "objects": {
            "value": [{"properties": {"fontSize": num(34), "fontColor": color(color_valor),
                                      "horizontalAlignment": lit("left")}}],
            "label": [{"properties": {"show": lit(True), "fontSize": num(11), "fontColor": color(GRIS),
                                      "position": lit("belowValue")}}],
            "accentBar": [{"properties": {"show": lit(True), "color": color(MORADO), "position": lit("Left")}}],
            "layout": [{"properties": {"alignment": lit("left")}}],
        },
        "visualContainerObjects": contenedor(),
        "drillFilterOtherVisuals": True,
    })


# Columnas y medidas usadas
GRUPO_ESTADO = col("dim_estado_entrega", "grupo_estado")
ESTADO_RUTA = col("dim_estado_ruta", "estado_ruta")
CHOFER = col("dim_conductor", "nombre_conductor")
CENTRO = col("dim_centro", "grupo_centro")
FECHA = col("dim_calendario", "Date")
GRANULARIDAD = col("Granularidad", "Granularidad")
RUTA = col("fact_ruta", "ruta")

# 1. Banda superior
forma("rr01banda", 0, 0, 2000, 62, MORADO)
texto("rr02logo", 14, 6, 160, 50, [("humanova", 24, "#FFFFFF", False)])
texto("rr03titulo", 172, 4, 420, 56, [("DASHBOARD DE RUTAS", 16, "#FFFFFF", True), ("RESUMEN", 9, "#FFFFFF", False)])

# 2. Filtros
segmentacion("rr04fecha", 1250, 2, 248, 58, FECHA, "Fecha", modo="Between")
segmentacion("rr05centro", 1506, 2, 156, 58, CENTRO, "Centro")
segmentacion("rr06chofer", 1668, 2, 156, 58, CHOFER, "Chofer")
segmentacion("rr07estado", 1830, 2, 162, 58, ESTADO_RUTA, "Estado de Ruta")

# 3. KPIs
tarjeta("rr08kpiprog", 12, 74, "Total Programados", "Total Programados")
tarjeta("rr09kpient", 12, 245, "Entregados", "🟢 Entregados")
tarjeta("rr10kpipar", 12, 416, "Parciales", "🟡 Parciales")
tarjeta("rr11kpinoent", 12, 586, "No Entregados", "🔴 No Entregados")
tarjeta("rr12kpicumpl", 12, 757, "% Cumplimiento", "% Cumplimiento", MORADO)

# 4a. Panel de la dona
forma("rr13paneldona", 258, 74, 410, 293, "#FFFFFF", 10)
colores_estado = {"Entregado": VERDE, "Entrega Parcial": AMBAR, "No Entregado": ROJO}
agregar("rr14dona", 266, 80, 394, 168, {
    "visualType": "donutChart",
    "query": {"queryState": {
        "Category": {"projections": [proy(GRUPO_ESTADO, activo=True)]},
        "Y": {"projections": [proy(med("Total Programados"), "Guías")]}}},
    "objects": {
        "legend": [{"properties": {"show": lit(True), "position": lit("Right"), "fontSize": num(10)}}],
        "labels": [{"properties": {"show": lit(False)}}],
        "dataPoint": [{"properties": {"fill": color(c)}, "selector": selector_categoria(GRUPO_ESTADO, k)}
                      for k, c in colores_estado.items()],
    },
    "visualContainerObjects": contenedor("Entregados · Parciales · No Entregados", fondo=False),
    "drillFilterOtherVisuals": True,
}, [filtro_categorico("fGrupoEstado", GRUPO_ESTADO, list(colores_estado))])
agregar("rr15entvsno", 266, 252, 394, 108, {
    "visualType": "hundredPercentStackedBarChart",
    "query": {"queryState": {"Y": {"projections": [proy(med("Entregados")), proy(med("No Entregados"))]}}},
    "objects": {
        "legend": [{"properties": {"show": lit(False)}}],
        "categoryAxis": [{"properties": {"show": lit(False)}}],
        "valueAxis": [{"properties": {"show": lit(False), "gridlineShow": lit(False)}}],
        "labels": [{"properties": {"show": lit(True), "color": color("#FFFFFF"), "fontSize": num(9)}}],
        "dataPoint": [{"properties": {"fill": color(VERDE)}, "selector": {"metadata": "medidas.Entregados"}},
                      {"properties": {"fill": color(ROJO)}, "selector": {"metadata": "medidas.No Entregados"}}],
    },
    "visualContainerObjects": contenedor("Entregados vs No Entregados", fondo=False, tam=9),
    "drillFilterOtherVisuals": True,
})

# 4b. Estados de ruta
agregar("rr16estados", 680, 74, 370, 293, {
    "visualType": "clusteredBarChart",
    "query": {"queryState": {
        "Category": {"projections": [proy(ESTADO_RUTA, activo=True)]},
        "Y": {"projections": [proy(med("Rutas"))]}},
        "sortDefinition": {"sort": [{"field": ESTADO_RUTA, "direction": "Ascending"}]}},
    "objects": {
        "dataPoint": [{"properties": {"fill": color(MORADO)}}],
        "labels": [{"properties": {"show": lit(True), "fontSize": num(10), "color": color(TEXTO)}}],
        "valueAxis": [{"properties": {"show": lit(False), "gridlineShow": lit(False)}}],
        "categoryAxis": [{"properties": {"showAxisTitle": lit(False), "fontSize": num(10)}}],
    },
    "visualContainerObjects": contenedor("Estados de Ruta"),
    "drillFilterOtherVisuals": True,
})

# 4c. Histórico de cumplimiento + botones
agregar("rr17historico", 1062, 74, 926, 293, {
    "visualType": "lineChart",
    "query": {"queryState": {
        "Category": {"projections": [proy(GRANULARIDAD, activo=True)]},
        "Y": {"projections": [proy(med("% Cumplimiento"))]}}},
    "objects": {
        "dataPoint": [{"properties": {"fill": color(MORADO)}}],
        "lineStyles": [{"properties": {"strokeWidth": lit(2), "showMarker": lit(True)}}],
        "valueAxis": [{"properties": {"start": num(0.6), "end": num(1), "showAxisTitle": lit(False)}}],
        "categoryAxis": [{"properties": {"showAxisTitle": lit(False)}}],
        "labels": [{"properties": {"show": lit(False)}}],
    },
    "visualContainerObjects": contenedor("Histórico de Cumplimiento (%)"),
    "drillFilterOtherVisuals": True,
})
segmentacion("rr18granularidad", 1336, 82, 190, 34, GRANULARIDAD, None, modo="Basic",
             filtros=[filtro_categorico("fGranularidad", GRANULARIDAD, ["Mes"])], unico=True, horizontal=True)

# 5a. Top 10 choferes
PCT = med("% Cumplimiento")
agregar("rr19choferes", 258, 380, 1050, 302, {
    "visualType": "tableEx",
    "query": {"queryState": {"Values": {"projections": [
        proy(med("Ranking Chofer"), "#"), proy(CHOFER, "Chofer"), proy(med("Entregados")),
        proy(med("No Entregados"), "No entregados"), proy(PCT)]}},
        "sortDefinition": {"sort": [{"field": PCT, "direction": "Descending"}]}},
    "objects": {
        "columnHeaders": [{"properties": {"fontColor": color("#FFFFFF"), "backColor": color(MORADO), "bold": lit(True)}}],
        "values": [{"properties": {"fontColor": color_medida("Color Cumplimiento")},
                    "selector": {**TODOS, "metadata": ref(PCT)}}],
        "columnFormatting": [{"properties": {"dataBars": {"positiveColor": color(VERDE), "negativeColor": color(ROJO),
                                                          "axisColor": color("#FFFFFF"), "reverseDirection": lit(False),
                                                          "hideText": lit(False)}},
                              "selector": {"metadata": ref(PCT)}}],
        "total": [{"properties": {"totals": lit(False)}}],
        "grid": [{"properties": {"gridVertical": lit(False), "rowPadding": num(4)}}],
    },
    "visualContainerObjects": contenedor("Cumplimiento por Chofer · Top 10"),
    "drillFilterOtherVisuals": True,
}, [filtro_medida("fTop10", "Ranking Chofer", 4, 10)])

# 5b. Cumplimiento por centro
agregar("rr20centros", 1320, 380, 668, 302, {
    "visualType": "clusteredBarChart",
    "query": {"queryState": {
        "Category": {"projections": [proy(CENTRO, "Centro", activo=True)]},
        "Y": {"projections": [proy(PCT)]}}},
    "objects": {
        "dataPoint": [{"properties": {"fill": color_medida("Color Cumplimiento")}, "selector": TODOS}],
        "labels": [{"properties": {"show": lit(True), "fontSize": num(11), "color": color(TEXTO)}}],
        "valueAxis": [{"properties": {"show": lit(False), "start": num(0), "end": num(1), "gridlineShow": lit(False)}}],
        "categoryAxis": [{"properties": {"showAxisTitle": lit(False), "fontSize": num(11)}}],
    },
    "visualContainerObjects": contenedor("Cumplimiento por Centro",
                                         subtitulo="Semáforo: verde ≥ 98 % · ámbar 95–98 % · rojo < 95 %"),
    "drillFilterOtherVisuals": True,
})

# 6. Tabla de excepciones
agregar("rr21excepciones", 258, 694, 1730, 222, {
    "visualType": "tableEx",
    "query": {"queryState": {"Values": {"projections": [
        proy(RUTA, "Ruta"), proy(CHOFER, "Chofer"), proy(CENTRO, "Centro"),
        proy(med("Total Programados"), "Documentos"), proy(med("Entregados")), proy(med("Pendientes")),
        proy(ESTADO_RUTA, "Estado de Ruta")]}},
        "sortDefinition": {"sort": [{"field": med("Pendientes"), "direction": "Descending"}]}},
    "objects": {
        "columnHeaders": [{"properties": {"fontColor": color("#FFFFFF"), "backColor": color(MORADO), "bold": lit(True)}}],
        "total": [{"properties": {"totals": lit(False)}}],
        "grid": [{"properties": {"gridVertical": lit(False), "rowPadding": num(3)}}],
    },
    "visualContainerObjects": contenedor("Tabla de Excepciones",
                                         subtitulo="Solo rutas con Entrega Parcial o No Entregado"),
    "drillFilterOtherVisuals": True,
}, [filtro_medida("fExcepciones", "Excepciones", 1, 0)])


# ---------- escritura ----------
def main(carpeta_report):
    raiz = Path(carpeta_report) / "definition" / "pages"
    pagina = raiz / PAGINA
    if pagina.exists():
        shutil.rmtree(pagina)
    (pagina / "visuals").mkdir(parents=True)
    page = {
        "$schema": SCHEMA_PAGE, "name": PAGINA, "displayName": "Resumen Rutas",
        "displayOption": "FitToPage", "height": 930, "width": 2000,
        "objects": {
            "background": [{"properties": {"color": color(FONDO), "transparency": num(0)}}],
            "outspace": [{"properties": {"color": color(FONDO), "transparency": num(0)}}],
        },
    }
    (pagina / "page.json").write_text(json.dumps(page, ensure_ascii=False, indent=2), encoding="utf-8")
    for v in visuales:
        d = pagina / "visuals" / v["name"]
        d.mkdir()
        (d / "visual.json").write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf-8")
    meta_path = raiz / "pages.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["pageOrder"] = [PAGINA] + [p for p in meta["pageOrder"] if p != PAGINA]
    meta["activePageName"] = PAGINA
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Página '{page['displayName']}' escrita con {len(visuales)} visuales en {pagina}")


if __name__ == "__main__":
    main(sys.argv[1])
