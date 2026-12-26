"""Nombre, edad y color de las unidades geológicas de las planchas del SGC, por símbolo.

Tabla unidades_sgc.json (armada con inventario_planchas/scripts/tabla_unidades.py) con lo que dicen las
geodatabases y los KMZ de todas las planchas. Si la plancha no trae el nombre de una unidad, se toma el de
otra plancha que usa el mismo símbolo y se marca como «probable»: un mismo símbolo puede ser otra unidad en
otra región.
"""
import json
import os
import re

_TABLA = None
_MINUSCULAS = None

# edad según las primeras letras del símbolo (convención del SGC); solo las que no se prestan a confusión
# (T fue «Terciario» en mapas viejos y «Triásico» en nuevos; P, Pérmico o Paleozoico: no se interpretan)
_EDADES = {"Q1": "Pleistoceno", "Q2": "Holoceno", "Q": "Cuaternario", "N1": "Mioceno", "N2": "Plioceno",
           "N": "Neógeno", "Ng": "Neógeno", "E1": "Paleoceno", "E2": "Eoceno", "E3": "Oligoceno", "Pg": "Paleógeno",
           "K1": "Cretácico inferior", "K2": "Cretácico superior", "K": "Cretácico", "J1": "Jurásico inferior",
           "J2": "Jurásico medio", "J3": "Jurásico superior", "J": "Jurásico", "MP": "Mesoproterozoico",
           "NP": "Neoproterozoico", "PP": "Paleoproterozoico"}
_TOKEN = re.compile(r"(Q[12]?|Ng|N[12]?|E[123]|Pg|K[12]?|J[123]?|MP|NP|PP)")


def tabla():
    global _TABLA
    if _TABLA is None:
        try:
            with open(os.path.join(os.path.dirname(__file__), "unidades_sgc.json"), encoding="utf-8") as fh:
                _TABLA = json.load(fh)
        except (OSError, ValueError):
            _TABLA = {}
    return _TABLA


def edad_por_simbolo(simbolo):
    """«Cretácico superior», «Jurásico a Cretácico»… o '' si las letras no dicen la edad sin ambigüedad."""
    s = (simbolo or "").strip()
    if re.search(r"[a-záéíóúñ]{3,}\s", s):           # «Neis de Macuira»: es un nombre, no un símbolo
        return ""
    m = _TOKEN.match(s)
    if not m:
        return ""
    resto = s[m.end():]
    m2 = _TOKEN.match(resto.lstrip("-/_ "))           # «E1E2tm», «K2-E1»: de una edad a otra
    if m2:
        tras = resto.lstrip("-/_ ")[m2.end():]
        if tras and not (tras[0].islower() or tras[0].isdigit()):
            m2 = None
    if not m2 and resto and not (resto[0].islower() or resto[0] in "-/_ " or resto[0].isdigit()):
        return ""                                     # otra mayúscula: no es la convención esperada
    edad = _EDADES[m.group(1)]
    if m2:
        edad = f"{edad} a {_EDADES[m2.group(1)]}"
    return edad


def leyenda(simbolo, plancha):
    """(nombre, descripción) de la unidad según la leyenda del mapa en PDF de esa plancha, o ('', '')."""
    v = tabla().get("leyendas", {}).get(str(plancha), {}).get((simbolo or "").strip())
    return (v[0], v[1]) if v else ("", "")


def buscar(simbolo, plancha):
    """(nombre, edad, origen, descripción). origen dice de dónde salió: '' si no se encontró nada."""
    global _MINUSCULAS
    s = (simbolo or "").strip()
    nom_ley, desc_ley = leyenda(s, plancha)
    nombres = tabla().get("nombres", {})
    opciones, exacto = nombres.get(s, []), True
    if not opciones and s:                            # «PDs» y «pDs»: el mismo símbolo escrito distinto
        if _MINUSCULAS is None:
            _MINUSCULAS = {}
            for k, v in nombres.items():
                _MINUSCULAS.setdefault(k.lower(), v)
        opciones, exacto = _MINUSCULAS.get(s.lower(), []), False
    nombre = edad = origen = ""
    propia = next((o for o in opciones if str(plancha) in o[2]), None) if exacto else None
    if nom_ley:
        nombre, origen = nom_ley, "SGC, leyenda del mapa de la plancha"
        ley = tabla()["leyendas"][str(plancha)][s]         # [nombre, descripción] y, si se leyó, la edad
        edad = ley[2] if len(ley) > 2 else (propia[1] if propia else "")
    elif propia:
        nombre, edad, origen = propia[0], propia[1], "SGC, misma plancha"
    elif opciones:
        o = opciones[0]
        nombre, edad = o[0], o[1]
        origen = f"probable: mismo símbolo en la plancha {', '.join(o[2][:4])}" + ("…" if len(o[2]) > 4 else "")
    if not edad:
        edad = edad_por_simbolo(s)
        if edad:
            edad += " (según el símbolo)"
    return nombre, edad, origen, desc_ley


def color(simbolo, plancha):
    """Color que usa el SGC para ese símbolo en esa plancha (de su KMZ), o el más usado en el país."""
    s = (simbolo or "").strip()
    t = tabla()
    return t.get("colores", {}).get(str(plancha), {}).get(s) or t.get("color_nacional", {}).get(s)
