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


def _en_linea(m, angulo, en):
    """Gira la capa de símbolo 'm' y la pone en 'en' (mm; x a lo largo de la línea, y negativo a la izquierda)."""
    m.setAngle(angulo)
    a = math.radians(-angulo)
    x, y = en
    m.setOffset(QPointF(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)))
    return m


def _flecha(color, angulo, en):
    """Flecha fina de los pliegues, como en la leyenda de las planchas (antes era la flecha gorda de QGIS)."""
    return _en_linea(_svg("M0 11V-5", "M0 -12L4 -2.5L0 -5L-4 -2.5Z", color=color, lado=26), angulo, en)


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
            media = "M-13 0H13L5 -4.5" if "dextral" in d else "M13 0H-13L-5 -4.5"
            s.appendSymbolLayer(_a_lo_largo(
                [_en_linea(_svg(media, color=color, lado=30), 0, (0, -1.0)),
                 _en_linea(_svg(media, color=color, lado=30), 180, (0, 1.0))],
                intervalo=25, desfase=12.5))
    elif familia == "pliegue" and not d.startswith("monoclinal"):
        anticlinal = "anticlinal" in d or "antiforma" in d
        volcado = "volcado" in d or "invertid" in d
        if anticlinal:                   # flechas que se alejan del eje
            flechas = [_flecha(color, 0, en=(0, -1.4)),
                       _flecha(color, 0 if volcado else 180,
                          en=(0.9 if volcado else 0, -1.4 if volcado else 1.4))]
        else:                            # sinclinal: flechas que llegan al eje
            flechas = [_flecha(color, 180, en=(0, -1.4)),
                       _flecha(color, 180 if volcado else 0,
                          en=(0.9 if volcado else 0, -1.4 if volcado else 1.4))]
        s.appendSymbolLayer(_a_lo_largo(flechas, colocacion=Qgis.MarkerLinePlacement.CentralPoint))
        if "cabeceo" in d:               # punta al final de la línea: hacia dónde se hunde el eje
            s.appendSymbolLayer(_a_lo_largo([_m(Qgis.MarkerShape.ArrowHeadFilled, 2.0, color, 0)],
                                            colocacion=Qgis.MarkerLinePlacement.LastVertex))
            if "doble" in d:
                s.appendSymbolLayer(_a_lo_largo([_m(Qgis.MarkerShape.ArrowHeadFilled, 2.0, color, 180)],
                                                colocacion=Qgis.MarkerLinePlacement.FirstVertex))
    return s


# ------------------------------------------------------------------ datos estructurales (puntos)
# Dibujos de la leyenda de las planchas (comprobados con los íconos de los 333 KMZ del SGC y con la leyenda del PDF
# de la 117). Todos en la posición de base: el dato buza (o la lineación se hunde) hacia el norte, así que basta
# girarlos con la dirección del buzamiento. Unidades: 10 = 1 mm; el centro es (0, 0) y «y» negativa es el norte.
_LADO_SVG = 60
_RAYA = "M-25 0H25"
_CORTADA = "M-25 0H-11M-6.5 0H6.5M11 0H25"         # medido en fotos aéreas: raya partida en tres
_ONDAS = "M-24 3C-22 -5 -14 -5 -12 3C-10 5 -8 5 -6 3C-4 -5 4 -5 6 3C8 5 10 5 12 3C14 -5 22 -5 24 3"
_GANCHO = "M0 -10V-3.5H-7A3.8 3.8 0 0 0 -7 4H-3.5A3.5 3.5 0 0 0 0 0.5V-4"      # capa invertida
_PICOS = ("M-9 11L8 -8M9 11L-8 -8", "M-13 -2C-12 -8 -8 -12 -2 -13L-6 -7L-8 -8ZM13 -2C12 -8 8 -12 2 -13L6 -7L8 -8Z")


def _svg(trazo="", lleno="", vacio="", color="#000000", grueso=2.2, lado=_LADO_SVG):
    """Capa de símbolo vectorial con el dibujo embebido (no depende de ningún archivo): 'trazo' son rayas, 'lleno'
    figuras rellenas y 'vacio' figuras con fondo blanco. El color se puede cambiar desde QGIS."""
    import base64

    from qgis.core import QgsSvgMarkerSymbolLayer
    m = lado / 2
    c = 'param(fill) #000000'
    t = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{lado}" height="{lado}" viewBox="{-m} {-m} {lado} {lado}">'
         f'<g stroke="{c}" stroke-width="{grueso}" stroke-linejoin="round">')
    if trazo:
        t += f'<path fill="none" d="{trazo}"/>'
    if vacio:
        t += f'<path fill="#ffffff" d="{vacio}"/>'
    if lleno:
        t += f'<path fill="{c}" stroke-width="0.6" d="{lleno}"/>'
    t += "</g></svg>"
    s = QgsSvgMarkerSymbolLayer("base64:" + base64.b64encode(t.encode("ascii")).decode("ascii"), lado / 10.0, 0)
    s.setFillColor(QColor(color))
    return s


_LINEAL = ("lineaci", "groove", "estría", "charnela", "rodding", "mullion", "budin", "estructura en lápiz",
           "marca en la base")
_CONOCIDAS = _LINEAL + ("capa", "estratific", "foliaci", "bandeado", "cúmulo", "diaclasa", "dique", "cizalla",
                        "inclinaci", "superficie", "domo", "cubeta", "falla menor", "°", "º")


def direccion(campos):
    """Expresión con la dirección del buzamiento (o hacia donde se hunde la lineación), en grados desde el norte.
    Primero giro_sgc, el giro con que el SGC dibujó el dato (sale del ícono del KMZ): en las planchas 2 a 6, 10, 72,
    98, 99… la columna «Rumbo» trae el rumbo y no la dirección del buzamiento, y sin esto quedaban giradas 90°."""
    hay = [f'to_real("{k}")' for n in ("giro_sgc", "rumbo", "azimut") for k in campos if k.lower() == n]
    return f"coalesce({', '.join('try(' + h + ')' for h in hay)})" if hay else None


def _dibujo(d, codigo=""):
    """(rayas, relleno, fondo blanco, gira) del dato estructural según su clase, como en la leyenda del SGC."""
    import re
    tipo = re.sub(r"\(.*?\)", "", d)   # «15º a 30º (horizontal)» es un rango de inclinación, no una capa horizontal
    horizontal, vertical, invertida = "horizontal" in tipo, "vertical" in tipo, "invertid" in tipo
    foto = "fotogeolog" in d or "indeterminad" in d or codigo.startswith("4000")
    circulo = "M-11 0A11 11 0 1 0 11 0A11 11 0 1 0 -11 0"
    if d.startswith(("domo", "cubeta")):
        cruz = "M-11 0H11M0 -11V11" if d.startswith("domo") else "M-7.8 -7.8L7.8 7.8M-7.8 7.8L7.8 -7.8"
        return circulo + cruz, "", "", False
    if any(p in d for p in _LINEAL):
        punta = "M0 -22L4.6 -11.5L0 -14L-4.6 -11.5Z"
        if vertical:
            return "", "M-10 0L0 -5.5L10 0L0 5.5Z", "", True
        if horizontal:                   # flecha de dos puntas
            return "M0 -15V15", punta + "M0 22L4.6 11.5L0 14L-4.6 11.5Z", "", True
        return "M0 22V-15", punta, "", True
    if "foliaci" in d:                   # metamórfica: figura llena; ígnea o sin decir cuál (07.01): vacía
        vacia = "ígnea" in d or codigo.startswith(("300", "07.01", "07.02"))
        if horizontal:
            raya, fig = "M-22 0H22M0 -22V22", "M0 -9L5 0L0 9L-5 0Z"
        elif vertical:
            raya, fig = "M-17 0H17", "M0 -10L5.5 0L0 10L-5.5 0Z"
        else:
            raya, fig = _RAYA, "M-6 0L0 -9L6 0Z"
        return (raya, "", fig, True) if vacia else (raya, fig, "", True)
    if "diaclasa" in d:
        if horizontal:
            return "M-20 0H20M0 -20V20", "M-5 -5H5V5H-5Z", "", True
        if vertical:
            return "M-22 0H22", "M-5 -5H5V5H-5Z", "", True
        return "M-24 0H24", "M-8.5 0V-8.5H8.5V0Z", "", True
    if "dique" in d:                     # raya doble
        if horizontal:
            return "M-20 -2.5H20M-20 2.5H20M-2.5 -20V20M2.5 -20V20", "", "", True
        if vertical:
            return "M-24 -2.5H24M-24 2.5H24M0 -10V10", "", "", True
        return "M-24 0H24M-24 5H24M0 0V-9", "", "", True
    if "cizalla" in d:                   # raya ondulada; con diente si es inclinada
        return _ONDAS + ("M0 -3V-13M-4 -8H4" if "inclinad" in d else ""), "", "", True
    if horizontal and foto:
        return "M-25 0H-6M6 0H25M0 -25V-6M0 6V25", "", "", False
    if d.startswith("superficie horizontal"):
        return "M-25 0H-6M6 0H25M0 -25V-6M0 6V25", "", "", False
    if horizontal:                       # cruz dentro de un círculo
        return circulo + "M-11 0H11M0 -11V11", "", "", False
    if vertical:
        return (_CORTADA if foto or d.startswith("superficie") else _RAYA) + "M0 -10V10", "", "", True
    if foto:                             # el número de dientes dice cuánto inclina
        base = _CORTADA + ("M0 0V5A4.5 4 0 0 1 -9 5V0" if invertida else "")
        if "indeterminad" in d:
            return base + "M0 0V-8", "M-3.5 -7L0 -15L3.5 -7Z", "", True
        if ">" in d:
            return base + "M0 0V-6", "", "M-4 -5L0 -14L4 -5Z", True
        if re.search(r"30\D+45", d):
            return base + "M-5 0V-10M0 0V-10M5 0V-10", "", "", True
        if re.search(r"15\D+30", d):
            return base + "M-2.8 0V-10M2.8 0V-10", "", "", True
        return base + "M0 0V-10", "", "", True
    if invertida:
        return _RAYA + _GANCHO, "", "", True
    return _RAYA + "M0 0V-9", "", "", True      # capa inclinada: la «T»


def estructural(clase, color, campos, codigo=""):
    """QgsMarkerSymbol del dato estructural según su clase (y su código del SGC, si se conoce), igual al de la
    leyenda de las planchas: triángulo lleno en la foliación, rectángulo en la diaclasa, flecha fina en la
    lineación, «T» en la estratificación…"""
    d = (clase or "").lower()
    trazo, lleno, vacio, girar = _dibujo(d, str(codigo or ""))
    if ("veta" in d or str(codigo or "").startswith("17.01")) and (color or "#000000").lower() == "#000000":
        color = "#ff0000"                # las vetas mineralizadas van en rojo en las planchas
    s = _simbolo_marcador([_svg(trazo, lleno, vacio, color or "#000000",
                                grueso=3.2 if "falla menor" in d else 2.2)])
    ang = direccion(campos)
    if girar and ang is not None:
        s.setDataDefinedAngle(QgsProperty.fromExpression(ang))
    if "icono_sgc" in campos:
        if not any(p in d for p in _CONOCIDAS):     # clase que no se sabe dibujar: el ícono del SGC, no una «T»
            s = _simbolo_marcador([_icono()])
        else:
            _con_icono(s, campos, girar)
    return s


def buzamiento(campos):
    """Etiquetas con el ángulo de buzamiento junto a la punta de cada dato, como en el mapa impreso, o None."""
    from qgis.core import QgsPalLayerSettings, QgsTextFormat
    b = next((k for n in ("buzamiento", "buz", "inclinación", "buzamiento del plano axial") for k in campos
              if k.lower() == n), None)
    if b is None:
        return None
    clase = 'lower(coalesce("Clase", \'\'))' if "Clase" in campos else "''"
    r = QgsPalLayerSettings()
    # sin número en los horizontales y verticales (el símbolo ya lo dice) ni en los datos sin medida (0)
    r.fieldName = (f"CASE WHEN try(to_real(\"{b}\")) > 0 AND {clase} NOT LIKE '%horizontal%' AND "
                   f"{clase} NOT LIKE '%vertical%' THEN to_string(round(to_real(\"{b}\"))) END")
    r.isExpression = True
    f = QgsTextFormat()
    f.setSize(6.5)
    r.setFormat(f)
    ang = direccion(campos)
    if ang is not None:
        r.placement = Qgis.LabelPlacement.OverPoint
        lejos = f"if({clase} LIKE '%lineaci%', 3.5, 2.4)"
        r.dataDefinedProperties().setProperty(
            QgsPalLayerSettings.Property.OffsetXY, QgsProperty.fromExpression(
                f"with_variable('a', radians(coalesce({ang}, 45)), "
                f"to_string({lejos} * sin(@a)) || ',' || to_string(-{lejos} * cos(@a)))"))
        r.offsetUnits = Qgis.RenderUnit.Millimeters
        r.placementSettings().setOverlapHandling(Qgis.LabelOverlapHandling.AllowOverlapIfRequired)
    return r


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
    ang = direccion(campos)
    medido = f"{ang} IS NOT NULL" if ang else None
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
    return any(k.lower() in ("rumbo", "azimut", "giro_sgc") for k in campos)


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
        capa = _svg(_PICOS[0], _PICOS[1], color=c, grueso=2.4, lado=32)       # dos picos cruzados; al revés si
        capa.setAngle(180 if inactiva else 0)                                 # la mina está abandonada
        return _simbolo_marcador([capa])
    if "dataci" in d or "radiom" in d or "geocronol" in d:
        return _simbolo_marcador([_m(Qgis.MarkerShape.Star, 3.2, "#ffffff", borde=0.4),
                                  _m(Qgis.MarkerShape.Star, 3.2, c, relleno=False, borde=0.4)])
    if "fosil" in d or "fósil" in d:
        return _simbolo_marcador([_letra("@", 3.8, c)])
    if "muestr" in d:
        return _simbolo_marcador([_m(Qgis.MarkerShape.Triangle, 2.2, "#ffffff", borde=0.35),
                                  _m(Qgis.MarkerShape.Triangle, 2.2, c, relleno=False, borde=0.35)])
    return None


def etiqueta_mina(campos):
    """Expresión con el mineral de cada mina (Au, Si, Ca…): cada plancha lo trae en una columna distinta."""
    hay = [f"nullif(\"{k}\", '')" for k in ("Nombre", "Atributo", "ATR") if k in campos]
    if not hay or "Clase" not in campos:
        return None
    return ("CASE WHEN lower(\"Clase\") LIKE '%mina%' OR lower(\"Clase\") LIKE '%cantera%' "
            f"THEN coalesce({', '.join(hay)}) END")
