"""Rellenos oficiales del SGC por número de carta de colores.

Las planchas del SGC simbolizan las unidades geológicas por el número de la carta de colores, que viene en el
campo «N.° carta de colores», «N°. Carta de Colores», «N°CartaColores»… de los KMZ y las geodatabases. Hay dos
cartas:
- la nueva, «021 Q2», «105 n6», «606 S»: número de tres cifras más la edad (Q2 = Holoceno);
- la de 2012, solo el número («21», «0021»), la del estilo style_Geologia_SGC_2012_V.2_jun.style.

carta_colores.json (armado una vez con inventario_planchas/scripts/carta_colores.py y el Python de ArcGIS Pro, a
partir de los MXD oficiales de las planchas y del estilo de 2012) trae para cada código sus capas de relleno de
abajo hacia arriba: color sólido, rayado (ángulo, separación, grosor y color de la línea, en puntos) e imagen
(PNG de la carpeta carta_colores, con los colores ya puestos). Con esto se arma el mismo relleno en QGIS.
"""
import base64
import json
import os
import re

from qgis.core import (Qgis, QgsFillSymbol, QgsLinePatternFillSymbolLayer, QgsLineSymbol, QgsRasterFillSymbolLayer,
                       QgsSimpleFillSymbolLayer, QgsSymbolLayerUtils)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

_CARPETA = os.path.dirname(__file__)
_TABLA = None
_IMAGENES = {}


def tabla():
    global _TABLA
    if _TABLA is None:
        try:
            with open(os.path.join(_CARPETA, "carta_colores.json"), encoding="utf-8") as fh:
                _TABLA = json.load(fh)
        except (OSError, ValueError):
            _TABLA = {"nueva": {}, "antigua": {}, "por_numero": {}}
    return _TABLA


def es_campo_carta(nombre):
    """«N.° carta de colores», «N°. Carta de Colores», «N°CartaColores», «No_CartaColores», «NCartaColor»…"""
    return bool(re.search(r"carta\s*_?\s*(de\s*)?colou?r", nombre or "", re.I))


def campo_carta(campos):
    return next((c for c in campos if es_campo_carta(c)), None)


def normalizar(codigo):
    """('nueva', '021 Q2') o ('antigua', '21') o (None, '') si no es un código de carta."""
    s = re.sub(r"\s+", " ", str(codigo or "")).strip()
    if s.endswith(".0") and s[:-2].isdigit():          # «21.0» si la columna se leyó como número
        s = s[:-2]
    m = re.fullmatch(r"(\d{1,4})\s*([A-Za-z][A-Za-z0-9]*)", s)
    if m:
        return "nueva", f"{int(m.group(1)):03d} {m.group(2)}"
    if re.fullmatch(r"\d{1,6}", s) and int(s) > 0:
        return "antigua", str(int(s))
    return None, ""


def _plancha(n):
    return str(n or "").strip().upper().lstrip("0")


def buscar(codigo, plancha=None):
    """Capas de relleno del código (lista), o None. Si el MXD de esa plancha pinta el código distinto que las
    demás, se usa el de la plancha. En la carta nueva, si la edad no coincide, se usa el mismo número (el número
    es el que define el relleno); un número solo que no está en la carta de 2012 (p. ej. «681») se busca como número
    de la carta nueva."""
    carta, c = normalizar(codigo)
    if not carta:
        return None
    t = tabla()
    e = t.get(carta, {}).get(c)
    if e is None:
        numero = c.split()[0] if carta == "nueva" else f"{int(c):03d}"
        alterno = t.get("por_numero", {}).get(numero)
        e = t["nueva"].get(alterno) if alterno else None
    if e is None:
        return None
    return e.get("por_plancha", {}).get(_plancha(plancha)) or e.get("capas")


def _rgb(texto):
    c = QgsSymbolLayerUtils.decodeColor(texto)          # «r,g,b,a»
    return c if c.isValid() else None


def _imagen(archivo):
    """La imagen como «base64:…»: así el estilo guardado en el GeoPackage no depende de la carpeta del plugin."""
    if archivo not in _IMAGENES:
        try:
            with open(os.path.join(_CARPETA, "carta_colores", archivo), "rb") as fh:
                _IMAGENES[archivo] = "base64:" + base64.b64encode(fh.read()).decode("ascii")
        except OSError:
            _IMAGENES[archivo] = None
    return _IMAGENES[archivo]


def _fijo_a_la_pagina(capa):
    """Rayas e imágenes alineadas con la pantalla (como ArcGIS), para que no se corten entre polígonos vecinos."""
    try:
        capa.setCoordinateReference(Qgis.SymbolCoordinateReference.Viewport)
    except (AttributeError, TypeError):           # QGIS anteriores a 3.24
        pass


def simbolo(codigo, plancha=None, contorno="90,90,90,255", ancho_contorno=0.1):
    """QgsFillSymbol con el relleno oficial del código (el del MXD de esa plancha, si difiere), o None si el código
    no está en la carta."""
    return _armar(buscar(codigo, plancha), contorno, ancho_contorno)


def simbolo_por_unidad(plancha, simbolo_ug, contorno="90,90,90,255", ancho_contorno=0.1):
    """Para las planchas cuyas unidades no traen número de carta (p. ej. la 137): el relleno que les da el MXD
    oficial de esa plancha según el símbolo de la unidad («Qgl», «Kirn»), o None."""
    capas = tabla().get("por_simbolo", {}).get(_plancha(plancha), {}).get(str(simbolo_ug or "").strip())
    return _armar(capas, contorno, ancho_contorno)


def _armar(lista, contorno, ancho_contorno):
    if not lista:
        return None
    capas = []
    for d in lista:                                        # de abajo hacia arriba
        try:
            if d["tipo"] == "solido":
                col = _rgb(d["color"])
                if col is None:
                    continue
                capa = QgsSimpleFillSymbolLayer(col, Qt.BrushStyle.SolidPattern, col, Qt.PenStyle.NoPen)
            elif d["tipo"] == "rayado":
                linea = QgsLineSymbol.createSimple({"line_color": d["color"], "line_width": str(d["ancho"]),
                                                    "line_width_unit": "Point", "capstyle": "flat"})
                capa = QgsLinePatternFillSymbolLayer()
                capa.setLineAngle(float(d["angulo"]))
                capa.setDistance(float(d["separacion"]))
                capa.setDistanceUnit(Qgis.RenderUnit.Points)
                if d.get("desfase"):
                    capa.setOffset(float(d["desfase"]))
                    capa.setOffsetUnit(Qgis.RenderUnit.Points)
                capa.setSubSymbol(linea)
                _fijo_a_la_pagina(capa)
            elif d["tipo"] == "imagen":
                ruta = _imagen(d["archivo"])
                if not ruta:
                    continue
                capa = QgsRasterFillSymbolLayer(ruta)
                capa.setWidth(float(d["ancho"]))
                capa.setSizeUnit(Qgis.RenderUnit.Points)
                if d.get("angulo"):
                    capa.setAngle(float(d["angulo"]))
                capa.setCoordinateMode(Qgis.SymbolCoordinateReference.Viewport)
            else:
                continue
        except Exception:          # un relleno raro no debe dejar la unidad sin símbolo
            continue
        capas.append(capa)
    if not capas:
        return None
    borde = QgsSimpleFillSymbolLayer(QColor(0, 0, 0, 0), Qt.BrushStyle.NoBrush, QColor(*map(int, contorno.split(","))),
                                     Qt.PenStyle.SolidLine, ancho_contorno)
    s = QgsFillSymbol(capas + [borde])
    return s


def color_principal(codigo):
    """El color sólido del código (para la leyenda o el campo color_sgc), o None."""
    for d in buscar(codigo) or []:
        if d["tipo"] == "solido":
            return d["color"]
    return None
