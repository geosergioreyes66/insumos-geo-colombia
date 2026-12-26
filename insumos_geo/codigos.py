"""Qué significa el código de cada falla, contacto, pliegue, dato estructural… de las planchas del SGC.

Tabla codigos_sgc.json (armada con inventario_planchas/scripts/tabla_codigos.py):
  - sistema viejo de 6 o 7 dígitos, que usan los KMZ: Anexo F de los Estándares de cartografía geológica
    digital 1:100.000 del SGC, v2 (2012). El mismo número cambia de sentido según el grupo (100000 es «falla
    definida» en las líneas y «capa inclinada» en los datos estructurales), así que el grupo sale del nombre
    de la capa;
  - sistema nuevo (01.01.02…), de la tabla TR_ModeloDatos de las geodatabases.
"""
import json
import os
import re

_TABLA = None

# palabra en el nombre de la capa -> grupo de la tabla
_GRUPO_CAPA = [
    (("estructural", "estratificac", "foliacion", "foliación", "diaclasa", "lineacion", "lineación"), "estructurales"),
    (("estacion", "estación", "mineria", "minería", "pozo", "veta", "muestra"), "otros_puntos"),
    (("isograda", "isógrada", "rasgo", "borde", "mineraliz"), "otras_lineas"),
]
# bloque de los códigos de 7 dígitos (Estándares §1.5.4)
_BLOQUES = {"10": "Isógrada", "12": "Mineralización", "13": "Pozo o campo de petróleo",
            "14": "Volcán o alteración hidrotermal", "15": "Paleontología", "17": "Evento glacial",
            "18": "Deformación en la roca", "19": "Punto de muestreo"}
# últimos tres dígitos («característica») cuando el código exacto no está en la tabla
_CARACTERISTICA = {
    "lineas": {"100": "inferido", "200": "incierto", "300": "cubierto", "400": "discordante", "500": "fallado",
               "600": "gradacional", "700": "ígneo", "800": "por geofísica", "900": "fotogeológico"},
    "estructurales": {"100": "horizontal", "200": "vertical", "300": "invertida"},
}


def tabla():
    global _TABLA
    if _TABLA is None:
        try:
            with open(os.path.join(os.path.dirname(__file__), "codigos_sgc.json"), encoding="utf-8") as fh:
                _TABLA = json.load(fh)
        except (OSError, ValueError):
            _TABLA = {}
    return _TABLA


def grupo_de_capa(nombre_capa, tipo):
    n = (nombre_capa or "").lower()
    for palabras, g in _GRUPO_CAPA:
        if any(p in n for p in palabras):
            return g
    return "otros_puntos" if tipo == "punto" else "lineas"


def campo_codigo(campos):
    return next((c for c in campos if re.sub(r"\s+", "", c).lower() in ("código", "codigo", "cod")), None)


def describir(codigo, nombre_capa, tipo):
    """Texto del código («Falla de rumbo dextral cubierta») o '' si no se sabe."""
    c = str(codigo or "").strip()
    if c.endswith(".0"):
        c = c[:-2]
    t = tabla()
    if not c or not t:
        return ""
    if c in t.get("modelo_nuevo", {}):
        return t["modelo_nuevo"][c]
    if not c.isdigit():
        return ""
    g = grupo_de_capa(nombre_capa, tipo)
    orden = [g] + [x for x in ("lineas", "estructurales", "otras_lineas", "otros_puntos") if x != g]
    if len(c) == 7:                                   # bloque de 2 dígitos + código de la tabla
        for x in ("otros_puntos", "otras_lineas") if tipo == "punto" else ("otras_lineas", "otros_puntos"):
            if c[1:] in t.get(x, {}):
                return t[x][c[1:]]
        return _BLOQUES.get(c[:2], "")
    if len(c) != 6:
        return ""
    if c in t.get(g, {}):
        if g == "estructurales" and c[:2] in ("41", "42", "43", "45"):   # 4nnnnn: medido por fotogeología
            return f"Inclinación por fotogeología {t[g][c]}"
        if g == "estructurales" and c[:3] == "300":       # 300nnn: datos medidos en rocas ígneas (Estándares, p. 24)
            return f"{t[g][c]} en roca ígnea"
        return t[g][c]
    if g == "otras_lineas" and c in t.get("lineas", {}):
        return t["lineas"][c]
    base = t.get(g, {}).get(c[:3] + "000")             # objeto conocido + característica
    carac = _CARACTERISTICA.get(g, {}).get(c[3:])
    if base and carac:
        return f"{base} ({carac})"
    return base or ""


def estilo_linea(descripcion, nombre_capa=""):
    """(familia, trazo) para dibujar una línea: familia falla|contacto|pliegue|lineamiento|otra;
    trazo solid|dash|dot|dashdot."""
    def fam(d):
        if "lineamiento" in d:
            return "lineamiento"
        if "contacto" in d or "discordancia" in d or "aureola" in d:      # antes que «falla»: contacto fallado
            return "contacto"
        if "falla" in d:
            return "falla"
        if any(p in d for p in ("sinclinal", "anticlinal", "monoclinal", "sinforma", "antiforma", "pliegue")):
            return "pliegue"
        return "otra"

    d = (descripcion or "").lower()
    familia = fam(d)
    if familia == "otra":
        familia = fam((nombre_capa or "").lower())
    if "cubiert" in d:
        trazo = "dot"
    elif "inferid" in d or "incierto" in d or "incierta" in d or "aproximad" in d:
        trazo = "dash"
    elif "fotogeol" in d:
        trazo = "dashdot"
    else:
        trazo = "solid"
    return familia, trazo
