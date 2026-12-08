"""Símbolos geológicos al estilo de las planchas del SGC, armados en QGIS a partir de la «Clase» de cada objeto
(lo que significa su código): triángulos de las fallas inversas, medias flechas de las de rumbo, barbillas de las
normales, flechas de anticlinales y sinclinales, y la «T» de los datos estructurales girada según el rumbo.

Son vectoriales: se ven nítidos a cualquier escala y sirven igual para el KMZ y para la geodatabase.
El lado de los dientes depende del sentido en que el SGC digitalizó cada línea, igual que en ArcGIS (el dibujo
oficial del KMZ queda aparte, como imagen, para comparar)."""
import math

from qgis.core import (Qgis, QgsLineSymbol, QgsMarkerLineSymbolLayer, QgsMarkerSymbol, QgsProperty,
                       QgsSimpleLineSymbolLayer, QgsSimpleMarkerSymbolLayer)
from qgis.PyQt.QtCore import QPointF, Qt
from qgis.PyQt.QtGui import QColor

from . import codigos

_ANCHOS = {"falla": 0.55, "pliegue": 0.45, "lineamiento": 0.3, "contacto": 0.25, "otra": 0.3}
_TRAZOS = {"solid": Qt.PenStyle.SolidLine, "dash": Qt.PenStyle.DashLine, "dot": Qt.PenStyle.DotLine,
           "dashdot": Qt.PenStyle.DashDotLine}
# Lado de los dientes de las fallas inversas respecto al sentido de digitalización: +1 izquierda, -1 derecha.
# Ajustado comparando con el dibujo oficial del KMZ.
LADO = -1


def _m(forma, tam, color, angulo=0.0, en=(0.0, 0.0), relleno=True, borde=0.25):
    """Marcador simple. 'en' es la posición (mm) en el marco de la línea o del rumbo: x a lo largo (o hacia el
    buzamiento), y negativo a la izquierda (o hacia donde apunta el rumbo). QGIS gira el desfase junto con el
    marcador, así que se deshace el giro propio del marcador."""
    m = QgsSimpleMarkerSymbolLayer(forma, tam, angulo)
    m.setColor(QColor(color) if relleno else QColor(0, 0, 0, 0))
    m.setStrokeColor(QColor(color))
    m.setStrokeWidth(borde)
    x, y = en
    if x or y:
        a = math.radians(-angulo)
        m.setOffset(QPointF(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)))
    return m


def _simbolo_marcador(capas):
    s = QgsMarkerSymbol()
    s.deleteSymbolLayer(0)
    for c in capas:
        s.appendSymbolLayer(c)
    return s


def _a_lo_largo(capas, intervalo=5.0, desfase=None, colocacion=Qgis.MarkerLinePlacement.Interval):
    ml = QgsMarkerLineSymbolLayer(True, intervalo)
    ml.setPlacements(colocacion)
    if colocacion == Qgis.MarkerLinePlacement.Interval:
        ml.setOffsetAlongLine(intervalo / 2 if desfase is None else desfase)
    ml.setSubSymbol(_simbolo_marcador(capas))
    return ml


def linea(clase, nombre_capa, color):
    """QgsLineSymbol para una línea geológica según su clase."""
    d = (clase or "").lower()
    familia, trazo = codigos.estilo_linea(clase, nombre_capa)
    base = QgsSimpleLineSymbolLayer(QColor(color), _ANCHOS[familia])
    base.setPenStyle(_TRAZOS[trazo])
    base.setPenCapStyle(Qt.PenCapStyle.RoundCap)
    s = QgsLineSymbol()
    s.changeSymbolLayer(0, base)
    y = -LADO          # y del lado de los dientes (negativo = izquierda)
    if familia == "falla" or (familia == "contacto" and "fallado" in d):
        inversa = "inversa" in d or "cabalgamiento" in d
        normal = "normal" in d
        if inversa:                      # triángulos llenos, del lado del bloque que sube
            s.appendSymbolLayer(_a_lo_largo(
                [_m(Qgis.MarkerShape.EquilateralTriangle, 1.4, color, 0 if y < 0 else 180, en=(0, 0.6 * y))], intervalo=7))
        if normal:                       # barbillas, del lado del bloque que baja
            s.appendSymbolLayer(_a_lo_largo(
                [_m(Qgis.MarkerShape.Line, 1.2, color, 0, en=(0, 0.6 * y), borde=0.4)], intervalo=7))
        if "dextral" in d or "sinestral" in d:
            # par de puntas de flecha, una a cada lado, en sentidos opuestos. Dextral: visto desde un lado, el
            # bloque de enfrente se mueve a la derecha (el de la izquierda avanza en el sentido de la línea).
            avanza = 0 if "dextral" in d else 180
            s.appendSymbolLayer(_a_lo_largo(
                [_m(Qgis.MarkerShape.ArrowHead, 1.5, color, avanza, en=(0.5, -0.9), relleno=False, borde=0.3),
                 _m(Qgis.MarkerShape.ArrowHead, 1.5, color, avanza + 180, en=(-0.5, 0.9), relleno=False,
                    borde=0.3)],
                intervalo=25, desfase=12.5))
    elif familia == "pliegue" and not d.startswith("monoclinal"):
        anticlinal = "anticlinal" in d or "antiforma" in d
        volcado = "volcado" in d or "invertid" in d
        if anticlinal:                   # flechas que se alejan del eje
            flechas = [_m(Qgis.MarkerShape.Arrow, 2.6, color, 0, en=(0, -1.4), borde=0.35),
                       _m(Qgis.MarkerShape.Arrow, 2.6, color, 0 if volcado else 180,
                          en=(0.9 if volcado else 0, -1.4 if volcado else 1.4), borde=0.35)]
        else:                            # sinclinal: flechas que llegan al eje
            flechas = [_m(Qgis.MarkerShape.Arrow, 2.6, color, 180, en=(0, -1.4), borde=0.35),
                       _m(Qgis.MarkerShape.Arrow, 2.6, color, 180 if volcado else 0,
                          en=(0.9 if volcado else 0, -1.4 if volcado else 1.4), borde=0.35)]
        s.appendSymbolLayer(_a_lo_largo(flechas, colocacion=Qgis.MarkerLinePlacement.CentralPoint))
        if "cabeceo" in d:               # punta al final de la línea: hacia dónde se hunde el eje
            s.appendSymbolLayer(_a_lo_largo([_m(Qgis.MarkerShape.ArrowHeadFilled, 2.0, color, 0)],
                                            colocacion=Qgis.MarkerLinePlacement.LastVertex))
            if "doble" in d:
                s.appendSymbolLayer(_a_lo_largo([_m(Qgis.MarkerShape.ArrowHeadFilled, 2.0, color, 180)],
                                                colocacion=Qgis.MarkerLinePlacement.FirstVertex))
    return s


# ------------------------------------------------------------------ datos estructurales (puntos)
def _rumbo(campos):
    """Ángulo del rumbo desde el norte. Ojo: el campo «Rumbo» del KMZ es en realidad la dirección del buzamiento
    (comprobado con los íconos que trae el KMZ de la plancha 121: Rumbo 166 se dibuja con la raya a 76° y el
    diente hacia 166°). La geodatabase trae el azimut del buzamiento. En los dos casos el rumbo es 90° menos."""
    if "Rumbo" in campos:
        return QgsProperty.fromExpression('"Rumbo" - 90')
    if "Azimut" in campos:
        return QgsProperty.fromExpression('"Azimut" - 90')
    return None


def estructural(clase, color, campos):
    """QgsMarkerSymbol del dato estructural según su clase. La raya larga va en el rumbo; el diente corto, hacia
    donde buza (regla de la mano derecha: el buzamiento queda 90° a la derecha del rumbo)."""
    d = (clase or "").lower()
    c = color or "#000000"
    import re
    tipo = re.sub(r"\(.*?\)", "", d)   # «15º a 30º (horizontal)» es un rango de inclinación, no una capa horizontal
    horizontal = "horizontal" in tipo
    vertical = "vertical" in tipo
    girar = True
    capas = []
    if d.startswith(("domo", "cubeta")):
        capas = [_m(Qgis.MarkerShape.Circle, 3.0, c, relleno=False, borde=0.3),
                 _m(Qgis.MarkerShape.Cross if d.startswith("domo") else Qgis.MarkerShape.Cross2, 3.0, c,
                    borde=0.4)]
        girar = False
    elif horizontal:                     # cruz dentro de un círculo
        capas = [_m(Qgis.MarkerShape.Circle, 3.0, c, relleno=False, borde=0.3),
                 _m(Qgis.MarkerShape.Cross, 3.0, c, borde=0.3)]
        girar = False
    elif "lineaci" in d:                 # flecha en la dirección de la lineación
        capas = [_m(Qgis.MarkerShape.Arrow, 3.5, c, 0, en=(0, -1.0), borde=0.35)]
    else:
        capas = [_m(Qgis.MarkerShape.Line, 4.0, c, 0, borde=0.45)]                    # rumbo
        lados = (1, -1) if vertical else (1,)
        for k in lados:
            if "foliaci" in d or "cizalla" in d:        # foliación: triángulo lleno hacia el buzamiento
                capas.append(_m(Qgis.MarkerShape.EquilateralTriangle, 1.3, c, 90 * k, en=(0.7 * k, 0)))
            elif "diaclasa" in d:                      # diaclasa: triángulo vacío
                capas.append(_m(Qgis.MarkerShape.EquilateralTriangle, 1.3, c, 90 * k, en=(0.7 * k, 0),
                                relleno=False, borde=0.3))
            else:                                      # estratificación y diques: la «T»
                capas.append(_m(Qgis.MarkerShape.Line, 1.5, c, 90, en=(0.75 * k, 0), borde=0.45))
        if "dique" in d:                               # dique: raya doble
            capas.append(_m(Qgis.MarkerShape.Line, 4.0, c, 0, en=(-0.5, 0), borde=0.3))
        if "invertid" in d:                            # capa invertida: gancho en la punta del diente
            capas.append(_m(Qgis.MarkerShape.HalfArc, 1.3, c, 0, en=(1.4, 0), relleno=False, borde=0.4))
    s = _simbolo_marcador(capas)
    ang = _rumbo(campos)
    if girar and ang is not None:
        s.setDataDefinedAngle(ang)
    if "icono_sgc" in campos:
        _con_icono(s, campos, girar)
    return s


def _icono():
    """Ícono PNG del SGC de cada punto (campo icono_sgc), tal como viene en el KMZ, ya girado."""
    from qgis.core import QgsRasterMarkerSymbolLayer, QgsSymbolLayer
    r = QgsRasterMarkerSymbolLayer("")
    r.setSize(12.0)                    # el PNG trae mucho margen transparente alrededor del símbolo
    r.setFixedAspectRatio(1.0)
    r.setDataDefinedProperty(QgsSymbolLayer.Property.Name, QgsProperty.fromField("icono_sgc"))
    return r


def _con_icono(s, campos, girar=True):
    """Donde el punto no trae rumbo (planchas cuyo KMZ solo da el código, como la 97), se dibuja el ícono del
    SGC en lugar del símbolo armado, que sin ángulo saldría siempre hacia el norte."""
    from qgis.core import QgsSymbolLayer
    medido = next((f'"{k}" IS NOT NULL' for k in ("Rumbo", "Azimut") if k in campos), None)
    if medido and girar:
        for k in range(s.symbolLayerCount()):
            s.symbolLayer(k).setDataDefinedProperty(QgsSymbolLayer.Property.LayerEnabled,
                                                    QgsProperty.fromExpression(medido))
        sin = f"NOT ({medido}) AND coalesce(\"icono_sgc\", '') <> ''"
    elif girar:                       # la capa no tiene rumbo en ningún punto: solo el ícono
        while s.symbolLayerCount() > 1:
            s.deleteSymbolLayer(1)
        s.changeSymbolLayer(0, _icono())
        return s
    else:                             # horizontal, domo, cubeta: no dependen del rumbo
        return s
    ic = _icono()
    ic.setDataDefinedProperty(QgsSymbolLayer.Property.LayerEnabled, QgsProperty.fromExpression(sin))
    s.appendSymbolLayer(ic)
    return s


def es_estructural(campos):
    return "Rumbo" in campos or "Azimut" in campos


def es_estructural_capa(nombre_capa, campos):
    """Datos estructurales aunque la plancha no traiga rumbo: por los campos o por el nombre de la capa."""
    return es_estructural(campos) or ("estructural" in (nombre_capa or "").lower() and "icono_sgc" in campos)


# ------------------------------------------------------------------ otros puntos (minas, dataciones, fósiles)
_FUENTE = "Segoe UI Symbol"


def _letra(caracter, tam, color, angulo=0.0):
    from qgis.core import QgsFontMarkerSymbolLayer
    m = QgsFontMarkerSymbolLayer(_FUENTE, caracter, tam, QColor(color), angulo)
    m.setStrokeWidth(0)
    return m


def punto(clase, color):
    """Símbolo de los puntos que no son datos estructurales (estaciones de campo, rasgos): picos cruzados para
    las minas (volteados y grises si están abandonadas o inactivas), estrella para dataciones, espiral para
    localidades fosilíferas. None si la clase no tiene símbolo propio."""
    d = (clase or "").lower()
    c = color or "#000000"
    if "mina" in d or "cantera" in d or "explotaci" in d or "socavón" in d or "socavon" in d:
        inactiva = any(p in d for p in ("abandon", "inactiv", "antigua"))
        return _simbolo_marcador([_letra("⚒", 5.5, "#555555" if inactiva else c, 180 if inactiva else 0)])
    if "dataci" in d or "radiom" in d or "geocronol" in d:
        return _simbolo_marcador([_m(Qgis.MarkerShape.Star, 3.2, "#ffffff", borde=0.4),
                                  _m(Qgis.MarkerShape.Star, 3.2, c, relleno=False, borde=0.4)])
    if "fosil" in d or "fósil" in d:
        return _simbolo_marcador([_letra("@", 3.8, c)])
    if "muestr" in d:
        return _simbolo_marcador([_m(Qgis.MarkerShape.Triangle, 2.2, "#ffffff", borde=0.35),
                                  _m(Qgis.MarkerShape.Triangle, 2.2, c, relleno=False, borde=0.35)])
    return None


ETIQUETA_MINA = ("CASE WHEN lower(\"Clase\") LIKE '%mina%' OR lower(\"Clase\") LIKE '%cantera%' "
                 "THEN coalesce(nullif(\"Nombre\", ''), nullif(\"Atributo\", '')) END")
