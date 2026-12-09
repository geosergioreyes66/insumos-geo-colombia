"""Consultas a los servicios ArcGIS REST y todo lo que vuelve legible una capa:
nombres claros, códigos traducidos, descripción en varias líneas, título y aviso al pasar el mouse."""
import html
import json
from urllib.parse import urlencode

from qgis.core import (QgsCoordinateReferenceSystem, QgsEditorWidgetSetup, QgsNetworkAccessManager,
                       QgsRendererCategory, QgsSymbol)
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtNetwork import QNetworkRequest

from .catalogo import OCULTOS

SRC = QgsCoordinateReferenceSystem("EPSG:4686")          # MAGNA-SIRGAS geográficas
_definiciones = {}


class ErrorServicio(RuntimeError):
    pass


def get_json(url, params=None):
    u = url + ("?" + urlencode(params) if params else "")
    rep = QgsNetworkAccessManager.instance().blockingGet(QNetworkRequest(QUrl(u)))
    try:
        j = json.loads(bytes(rep.content()).decode("utf-8"))
    except ValueError:
        raise ErrorServicio(f"el servicio no respondió ({rep.errorString() or 'respuesta vacía'})")
    if isinstance(j, dict) and "error" in j:
        raise ErrorServicio(j["error"].get("message") or "error del servicio")
    return j


def post_json(url, params):
    """Igual que get_json pero por POST (para mandar polígonos largos sin pasar el límite de la URL)."""
    req = QNetworkRequest(QUrl(url))
    req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/x-www-form-urlencoded")
    rep = QgsNetworkAccessManager.instance().blockingPost(req, urlencode(params).encode("utf-8"))
    try:
        j = json.loads(bytes(rep.content()).decode("utf-8"))
    except ValueError:
        raise ErrorServicio(f"el servicio no respondió ({rep.errorString() or 'respuesta vacía'})")
    if isinstance(j, dict) and "error" in j:
        raise ErrorServicio(j["error"].get("message") or "error del servicio")
    return j


def poligono_esri(geom4686, max_vertices=400):
    """Polígono en formato ArcGIS (anillos exteriores en sentido horario, como pide Esri), simplificado si
    tiene demasiados vértices; se ensancha un poco para no perder bordes al simplificar."""
    g = geom4686
    tol = 0.00002
    while g.constGet().nCoordinates() > max_vertices and tol < 0.01:
        g = geom4686.buffer(tol, 4).simplify(tol)
        tol *= 2
    anillos = []
    partes = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
    for poli in partes:
        for k, anillo in enumerate(poli):
            pts = [(p.x(), p.y()) for p in anillo]
            area2 = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))
            horario = area2 < 0
            if (k == 0) != horario:        # exterior horario, huecos antihorario
                pts.reverse()
            anillos.append([[round(x, 7), round(y, 7)] for x, y in pts])
    return json.dumps({"rings": anillos, "spatialReference": {"wkid": 4686}})


def definicion(capa):
    """Campos, alias, dominios y leyenda que publica el servicio (una vez por sesión)."""
    url = capa["url"]
    if url not in _definiciones:
        _definiciones[url] = get_json(url, {"f": "json"})
    return _definiciones[url]


def traducciones(capa):
    """{campo: {código: texto}} con los dominios y las etiquetas de la leyenda del servicio."""
    d = definicion(capa)
    t = {}
    for f in d.get("fields", []):
        dom = f.get("domain") or {}
        if dom.get("codedValues"):
            t[f["name"]] = {str(c["code"]): c["name"] for c in dom["codedValues"]}
    rend = (d.get("drawingInfo") or {}).get("renderer") or {}
    campo = rend.get("field1")
    if campo and campo not in t:
        etiquetas = {str(i.get("value")): i.get("label") for i in rend.get("uniqueValueInfos", [])
                     if i.get("label") and str(i.get("label")) != str(i.get("value"))}
        if etiquetas:
            t[campo] = etiquetas
    return t


def alias(capa):
    d = definicion(capa)
    a = {f["name"]: f.get("alias") for f in d.get("fields", []) if f.get("alias") and f["alias"] != f["name"]}
    a.update(capa.get("alias", {}))
    return a


def ocultos(capa):
    return set(OCULTOS) | set(capa.get("ocultar", []))


# ------------------------------------------------------------------ capa de QGIS legible
def configurar_capa(qcapa, capa):
    """Alias, listas de códigos, campos ocultos, descripción multilínea, título y aviso del mapa."""
    nombres = qcapa.fields().names()
    al, tr, oc = alias(capa), traducciones(capa), ocultos(capa)
    al.setdefault("AREA_HA", "Área (ha)")
    al.setdefault("LONG_KM", "Longitud (km)")
    al.setdefault("AREA_HA_REC", "Área dentro del área de trabajo (ha)")
    for i, n in enumerate(nombres):
        if n in al:
            qcapa.setFieldAlias(i, al[n])
        if n in oc:
            qcapa.setEditorWidgetSetup(i, QgsEditorWidgetSetup("Hidden", {}))
        elif n == capa.get("desc"):
            qcapa.setEditorWidgetSetup(i, QgsEditorWidgetSetup("TextEdit", {"IsMultiline": True, "UseHtml": False}))
        elif n in tr:
            mapa = [{texto: codigo} for codigo, texto in tr[n].items()]
            if "0" not in tr[n]:
                mapa.append({"Sin dato": "0"})
            qcapa.setEditorWidgetSetup(i, QgsEditorWidgetSetup("ValueMap", {"map": mapa}))
    titulo = capa.get("titulo")
    if titulo in nombres:
        qcapa.setDisplayExpression(f'represent_value("{titulo}")' if titulo in tr else f'"{titulo}"')
    partes = []
    if titulo in nombres:
        partes.append(f'<b>[% represent_value("{titulo}") %]</b>')
    if capa.get("desc") in nombres:
        partes.append(f'[% represent_value("{capa["desc"]}") %]')
    for n in capa.get("extra", []) + ["AREA_HA", "AREA_HA_REC", "LONG_KM"]:
        if n in nombres and n != titulo:
            partes.append(f'<small>{html.escape(al.get(n, n))}: [% represent_value("{n}") %]</small>')
    if partes:
        qcapa.setMapTipTemplate('<div style="max-width:440px">' + "<br>".join(partes) + "</div>")


def copiar_estilo(qcapa, renderer_servicio, campo_presente=None, valores=None):
    """Copia la simbología del servicio (renderer de la capa en vivo); si es categorizada,
    deja solo las categorías presentes."""
    if renderer_servicio is None:
        return
    r = renderer_servicio.clone()
    if r.type() == "categorizedSymbol" and valores is not None:
        for i in reversed(range(len(r.categories()))):
            if str(r.categories()[i].value()) not in valores:
                r.deleteCategory(i)
        # valores que la leyenda del servicio no trae (p. ej. al juntar dos departamentos): se dibujan igual
        faltan = sorted(set(valores) - {str(c.value()) for c in r.categories()})
        for k, v in enumerate(faltan):
            s = QgsSymbol.defaultSymbol(qcapa.geometryType())
            s.setColor(QColor.fromHsv((k * 47) % 360, 120, 230))
            r.addCategory(QgsRendererCategory(v, s, v))
    qcapa.setRenderer(r)



def _fuente_lista(familia):
    """Deja disponible en QGIS la fuente de los símbolos (Wingdings viene con Windows; «ESRI Default Marker» se
    busca en ArcGIS Pro o en las fuentes que publica el SGC)."""
    from qgis.PyQt.QtGui import QFontDatabase
    if familia in QFontDatabase.families():
        return True
    try:
        from .fuentes_pdf import buscar
        ruta = buscar(familia)
    except Exception:
        ruta = None
    return bool(ruta) and QFontDatabase.addApplicationFont(ruta) >= 0


def _simbolo_oficial(capas):
    """Símbolo de QGIS con las capas del MXD (de arriba hacia abajo en el MXD; QGIS las quiere al revés): color de
    fondo, achurados (líneas) y tramas de caracteres repetidos (cruces, puntos, «v»…). Medidas en puntos."""
    from qgis.core import (QgsFillSymbol, QgsFontMarkerSymbolLayer, QgsLinePatternFillSymbolLayer, QgsLineSymbol,
                           QgsMarkerSymbol, QgsPointPatternFillSymbolLayer, QgsSimpleFillSymbolLayer,
                           QgsSimpleLineSymbolLayer, Qgis)
    from qgis.PyQt.QtCore import Qt
    pt = Qgis.RenderUnit.Points
    s = QgsFillSymbol()
    s.deleteSymbolLayer(0)
    for c in reversed(capas):
        color = QColor(*c["color"]) if c.get("color") else QColor(0, 0, 0)
        if c["tipo"] == "relleno":
            l = QgsSimpleFillSymbolLayer(color, Qt.BrushStyle.SolidPattern, color, Qt.PenStyle.NoPen)
        elif c["tipo"] == "borde":
            l = QgsSimpleFillSymbolLayer(color, Qt.BrushStyle.NoBrush, color, Qt.PenStyle.SolidLine, c.get("ancho", 0.16))
            l.setStrokeWidthUnit(pt)
        elif c["tipo"] == "achurado":
            l = QgsLinePatternFillSymbolLayer()
            l.setLineAngle(c.get("angulo", 0))
            l.setDistance(c.get("separacion", 3)); l.setDistanceUnit(pt)
            l.setOffset(c.get("desfase", 0)); l.setOffsetUnit(pt)
            linea = QgsSimpleLineSymbolLayer(color, c.get("ancho", 0.4))
            linea.setWidthUnit(pt)
            l.setSubSymbol(QgsLineSymbol([linea]))
        elif c["tipo"] == "caracter":
            if not _fuente_lista(c.get("fuente", "")):
                continue
            m = QgsFontMarkerSymbolLayer(c["fuente"], chr(int(c["codigo"])), c.get("tam", 4), color)
            m.setSizeUnit(pt)
            l = QgsPointPatternFillSymbolLayer()
            l.setDistanceX(c.get("paso_x", 7)); l.setDistanceY(c.get("paso_y", 7))
            l.setDistanceXUnit(pt); l.setDistanceYUnit(pt)
            l.setOffsetX(c.get("desfase_x", 0)); l.setOffsetY(c.get("desfase_y", 0))
            l.setOffsetXUnit(pt); l.setOffsetYUnit(pt)
            l.setSubSymbol(QgsMarkerSymbol([m]))
        else:
            continue
        s.appendSymbolLayer(l)
    return s if s.symbolLayerCount() else None


def colores_oficiales(qcapa, archivo):
    """Pone a cada unidad el símbolo del mapa oficial impreso: color de fondo, achurados y tramas. El servicio del
    SGC (Mapa Geológico de Colombia 2023) publica otro color: en 143 de sus 194 unidades no coincide con el MXD
    oficial (en las unidades con trama pone el color de la trama como fondo) y no trae las tramas.
    'archivo': JSON del plugin {símbolo: [capas]} sacado del MXD (inventario_planchas/mgc2023)."""
    import os
    r = qcapa.renderer()
    if r is None or r.type() != "categorizedSymbol":
        return
    try:
        with open(os.path.join(os.path.dirname(__file__), archivo), encoding="utf-8") as fh:
            tabla = json.load(fh)
    except (OSError, ValueError):
        return
    for i, c in enumerate(r.categories()):
        capas = tabla.get(str(c.value()))
        s = _simbolo_oficial(capas) if capas else None
        if s is not None:
            r.updateCategorySymbol(i, s)
    qcapa.triggerRepaint()

def _linea_oficial(capas):
    """Símbolo de línea de QGIS con las capas del MXD oficial (fallas y pliegues): líneas con sus guiones y
    caracteres de fuentes ESRI repetidos a lo largo de la línea (dientes, flechas) o en puntos fijos (0 = inicio,
    0,5 = mitad, 1 = final: el símbolo del pliegue y sus cabeceos). Medidas en puntos."""
    from qgis.core import (QgsFontMarkerSymbolLayer, QgsLineSymbol, QgsMarkerLineSymbolLayer, QgsMarkerSymbol,
                           QgsSimpleLineSymbolLayer, Qgis)
    pt = Qgis.RenderUnit.Points
    s = QgsLineSymbol()
    s.deleteSymbolLayer(0)
    donde = {0: Qgis.MarkerLinePlacement.FirstVertex, 1: Qgis.MarkerLinePlacement.LastVertex}
    for c in reversed(capas):
        color = QColor(*c.get("color", [0, 0, 0]))
        if c["tipo"] == "linea":
            l = QgsSimpleLineSymbolLayer(color, c.get("ancho", 0.5))
            l.setWidthUnit(pt)
            if c.get("guiones"):
                l.setUseCustomDashPattern(True)
                l.setCustomDashVector([float(x) for x in c["guiones"]])
                l.setCustomDashPatternUnit(pt)
        elif c["tipo"] == "caracter":
            if not _fuente_lista(c["fuente"]):
                continue
            m = QgsFontMarkerSymbolLayer(c["fuente"], chr(int(c["codigo"])), c.get("tam", 8), color, -c.get("giro", 0))
            m.setSizeUnit(pt)
            l = QgsMarkerLineSymbolLayer(True)
            if "posiciones" in c:
                lugares = Qgis.MarkerLinePlacements()
                for pos in c["posiciones"]:
                    lugares |= donde.get(pos, Qgis.MarkerLinePlacement.CentralPoint)
                l.setPlacements(lugares)
            else:
                l.setPlacements(Qgis.MarkerLinePlacements(Qgis.MarkerLinePlacement.Interval))
                l.setInterval(c.get("intervalo", 20)); l.setIntervalUnit(pt)
                l.setOffsetAlongLine(c.get("inicio", 0)); l.setOffsetAlongLineUnit(pt)
                l.setOffset(-c.get("desplazado", 0)); l.setOffsetUnit(pt)
            l.setSubSymbol(QgsMarkerSymbol([m]))
        else:
            continue
        s.appendSymbolLayer(l)
    return s if s.symbolLayerCount() else None


def lineas_oficiales(qcapa, archivo, grupo):
    """Fallas o pliegues con el símbolo del mapa oficial impreso (MXD del SGC), por el campo «Tipo». 'grupo':
    «Fallas» o «Pliegues» dentro del JSON del plugin."""
    import os
    r = qcapa.renderer()
    if r is None or r.type() != "categorizedSymbol":
        return
    try:
        with open(os.path.join(os.path.dirname(__file__), archivo), encoding="utf-8") as fh:
            tabla = json.load(fh).get(grupo, {})
    except (OSError, ValueError):
        return
    for i, c in enumerate(r.categories()):
        capas = tabla.get(str(c.value())) or _componer_linea(tabla, c.label() or str(c.value()))
        s = _linea_oficial(capas) if capas else None
        if s is not None:
            r.updateCategorySymbol(i, s)
    qcapa.triggerRepaint()


GUIONES = {"cubiert": [0.18, 2.34], "inferid": [5.5, 3.3]}


def _componer_linea(tabla, texto):
    """Símbolo de un tipo que el mapa 2023 no tiene (el de 2007 trae códigos y más variantes: «Falla normal
    inferida», «Sinclinal volcado con cabeceo cubierto», «Anticlinal con flancos invertidos»…): se arma con las
    piezas del 2023. Base (falla de cierto tipo, anticlinal o sinclinal, volcado o no) + cabeceos + trazo de la
    línea (cubierta = punteada, inferida = trazos). Devuelve None si no reconoce el tipo."""
    import copy
    import unicodedata
    t = "".join(ch for ch in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(ch) != "Mn")
    t = t.replace("invetidos", "invertidos").replace("volcaco", "volcado")
    claves = {"".join(ch for ch in unicodedata.normalize("NFD", k.lower()) if unicodedata.category(ch) != "Mn"): k
              for k in tabla}
    trazo = next((g for k, g in GUIONES.items() if k in t), None)
    base_txt = t
    for k in ("cubierta", "cubierto", "inferida", "inferido"):
        base_txt = base_txt.replace(" " + k, "")
    if "pliegue" in t or "anticlinal" in t or "sinclinal" in t:
        clase = "anticlinal" if "anticlinal" in t else "sinclinal"
        volcado = "volcado" in t or "flancos invertidos" in t
        cabeceo = "doble cabeceo" if "doble cabeceo" in t else ("cabeceo" if "cabeceo" in t else "")
        base = claves.get(f"{clase} volcado" if volcado else clase)
        if not base:
            return None
        capas = copy.deepcopy(tabla[base])
        if cabeceo:
            con = claves.get(f"{clase} con {cabeceo}")
            if con:
                capas = [x for x in copy.deepcopy(tabla[con]) if x["tipo"] == "caracter" and x.get("codigo") == 40] + capas
    else:
        base = claves.get(base_txt)
        if not base:
            return None
        capas = copy.deepcopy(tabla[base])
    if trazo:
        for x in capas:
            if x["tipo"] == "linea":
                x["guiones"] = trazo
    return capas

# ------------------------------------------------------------------ consulta con clic
def partes_en(capa, xmin, ymin, xmax, ymax):
    """URLs de la capa que tocan esa caja (EPSG:4686). Una capa normal es una sola parte."""
    if not capa.get("partes"):
        return [capa["url"]]
    return [u for u, (a, b, c, d) in capa["partes"] if a <= xmax and c >= xmin and b <= ymax and d >= ymin]


def consultar_punto(capa, x, y):
    """Objetos de la capa en el punto (x, y en EPSG:4686). Devuelve lista de atributos;
    None si la capa es una imagen sin valores (solo colores)."""
    if capa.get("tipo") == "kmz":                    # mapa editable: se baja la plancha del punto y se busca ahí
        from .consulta_plancha import consultar
        return consultar(capa, x, y)
    if capa.get("tipo") == "imagen":
        if not capa.get("consultable"):
            return None
        from .imagen import valor_pixel
        return valor_pixel(capa, x, y)
    if capa.get("partes"):
        res = []
        for u in partes_en(capa, x, y, x, y):
            res += consultar_punto(dict(capa, url=u, partes=None), x, y)
        return res[:5]
    tipo = definicion(capa).get("geometryType", "")
    if "Point" in tipo or "Polyline" in tipo:        # puntos y líneas: buscar a unos 150 m
        r = 0.0015
        geo = {"geometry": f"{x - r},{y - r},{x + r},{y + r}", "geometryType": "esriGeometryEnvelope"}
    else:
        geo = {"geometry": f"{x},{y}", "geometryType": "esriGeometryPoint"}
    j = get_json(capa["url"] + "/query", dict(geo, inSR="4686", spatialRel="esriSpatialRelIntersects",
                                              outFields="*", returnGeometry="false", f="json"))
    return [f.get("attributes", {}) for f in j.get("features", [])][:5]


def html_objeto(capa, atr):
    """Ficha HTML de un objeto: título, descripción completa y el resto de campos con nombres claros."""
    al, tr, oc = alias(capa), traducciones(capa), ocultos(capa)

    def valor(n):
        v = atr.get(n)
        if v is None or str(v).strip() == "":
            return ""
        v = tr.get(n, {}).get(str(v), v)
        if isinstance(v, float):
            v = f"{v:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
        s = html.escape(str(v).strip())          # algunos enlaces del SGC traen un espacio al final
        return f'<a href="{s}">{s}</a>' if s.startswith("http") else s

    filas = []
    # el mapa editable (consulta_plancha) arma su propia ficha: título y descripción en «__titulo» y «__desc»
    c_titulo = "__titulo" if "__titulo" in atr else capa.get("titulo")
    c_desc = "__desc" if "__desc" in atr else capa.get("desc")
    titulo = valor(c_titulo) if c_titulo else ""
    if titulo:
        filas.append(f"<div style='font-size:13px'><b>{titulo}</b></div>")
    desc = valor(c_desc) if c_desc else ""
    if desc:
        filas.append(f"<div style='margin:2px 0 4px 0'>{desc}</div>")
    otros = [n for n in atr if n not in oc and n not in (c_titulo, c_desc) and not n.startswith("__")]
    orden = [n for n in capa.get("extra", []) if n in otros] + [n for n in otros if n not in capa.get("extra", [])]
    tabla = "".join(f"<tr><td style='color:#666;padding-right:8px'>{html.escape(al.get(n, n))}</td><td>{valor(n)}</td></tr>"
                    for n in orden if valor(n))
    if tabla:
        filas.append(f"<table style='font-size:11px'>{tabla}</table>")
    return "".join(filas) or "<i>sin atributos</i>"
