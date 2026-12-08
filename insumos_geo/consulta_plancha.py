"""«Consultar con clic» sobre el mapa editable de las planchas 1:100.000 del SGC.

El mapa editable no es un servicio en línea: es el KMZ o la geodatabase de cada plancha. Al hacer clic se busca
la plancha del punto en el índice del SGC, se baja su mapa una sola vez (queda en %TEMP%\\insumos_geo_consulta y
en memoria mientras QGIS esté abierto) y se responde qué unidad geológica hay en el punto y qué fallas, pliegues,
contactos o datos estructurales hay a menos de unos 150 m. Mismo orden que la descarga: primero la geodatabase con
nombres de unidades, si no el KMZ, y si no la geodatabase aunque no traiga nombres.
"""
import os
import tempfile
from urllib.parse import quote

from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsNetworkAccessManager,
                       QgsPointXY, QgsProject, QgsRectangle)
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

CARPETA = os.path.join(tempfile.gettempdir(), "insumos_geo_consulta")
RADIO = 0.00135                       # unos 150 m en grados
_CACHE = {}                           # plancha -> capas
_SRC = QgsCoordinateReferenceSystem("EPSG:4686")
_NO_MOSTRAR = {"color_sgc", "shape_length", "shape_area", "objectid", "fid", "ruleid", "override", "simbolo",
               "símbolo", "nombre ug", "nombre ugm", "símbolo ug", "símbolo ugm", "edad", "descripción", "descripcion",
               "código", "codigo", "cod", "clase", "plancha", "shape_leng", "globalid", "id"}


def _numero(v):
    s = str(v).strip()
    return s[:-2] if s.endswith(".0") else s


def _bajar_archivo(ruta):
    rep = QgsNetworkAccessManager.instance().blockingGet(
        QNetworkRequest(QUrl("https://recordcenter.sgc.gov.co" + quote(ruta))))
    estado = rep.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    return bytes(rep.content()) if estado == 200 else None


def _de_gdb(n, exigir_unidades):
    from . import gdb_plancha, kmz_plancha
    ruta = kmz_plancha.indice(n).get("gdb")
    if not ruta:
        return []
    carpeta = os.path.join(CARPETA, f"pl{n}_" + ruta.rsplit("/", 1)[1])
    try:
        datos = gdb_plancha.leer(carpeta, gdb_plancha.bajar(ruta, carpeta, _bajar_archivo))
    except Exception:
        return []
    if not datos:
        return []
    if exigir_unidades and not any(c["tipo"] == "poligono" and c["nombre"] == "Unidades geológicas"
                                   and "Nombre UG" in c["campos"] for c in datos):
        return []
    capas = []
    for c in datos:
        srs = QgsCoordinateReferenceSystem.fromWkt(c["srs_wkt"]) if c["srs_wkt"] else QgsCoordinateReferenceSystem()
        a4686 = QgsCoordinateTransform(srs, _SRC, QgsProject.instance()) if srs.isValid() else None
        simbolo = next((k for k in ("Símbolo UG", "Símbolo UGM", "COD", "NMG", "Cod", "SIMBOLO") if k in c["campos"]),
                       None)
        nombre_ug = next((k for k in ("Nombre UG", "Nombre UGM") if k in c["campos"]), None)
        objetos = []
        for wkb, atr in c["objetos"]:
            g = QgsGeometry()
            g.fromWkb(wkb)
            if g.isEmpty():
                continue
            if a4686:
                g.transform(a4686)
            atr = {k: (v if isinstance(v, str) else str(v)) for k, v in atr.items() if v is not None}
            if c["tipo"] == "poligono" and simbolo:
                atr["__simbolo"] = atr.get(simbolo, "").strip()
                if nombre_ug and atr.get(nombre_ug):
                    atr["__nombre"] = atr[nombre_ug]
                if atr.get("Edad"):
                    atr["__edad"] = atr["Edad"]
            objetos.append((g, atr))
        capas.append(dict(nombre=c["nombre"], tipo=c["tipo"], campos=c["campos"], objetos=objetos,
                          fuente="geodatabase del mapa"))
    return capas


def _de_kmz(n, url_pdf):
    from . import kmz_plancha
    ruta = os.path.join(CARPETA, f"plancha_{n}.kmz")
    if not (os.path.exists(ruta) and os.path.getsize(ruta) > 1000):
        url = kmz_plancha.indice(n).get("kmz") or (kmz_plancha.url_kmz(url_pdf, n) if url_pdf else None)
        datos = kmz_plancha.bajar(url) if url else None
        if datos is None:
            return []
        with open(ruta, "wb") as fh:
            fh.write(datos)
    try:
        leidas = kmz_plancha.leer(ruta)
    except Exception:
        return []
    capas = []
    for c in leidas:
        if c["tipo"] == "poligono":
            kmz_plancha.marcar_unidades(c["objetos"])
        capas.append(dict(nombre=c["nombre"], tipo=c["tipo"], campos=c["campos"],
                          objetos=[(g, atr) for g, atr, _ in c["objetos"]], fuente="KMZ del SGC"))
    return capas


def capas_plancha(n, url_pdf=None):
    """Capas del mapa editable de la plancha (geometrías en EPSG:4686), bajadas una sola vez."""
    if n not in _CACHE:
        os.makedirs(CARPETA, exist_ok=True)
        _CACHE[n] = _de_gdb(n, True) or _de_kmz(n, url_pdf) or _de_gdb(n, False)
    return _CACHE[n]


def _otros(atr, campos):
    """Campos propios del objeto que valen la pena mostrar (nombre de la falla, rumbo, buzamiento…)."""
    salida = {}
    for k in campos:
        v = str(atr.get(k, "")).strip()
        if not v or v.lower() in ("<null>", "none", "null") or k.startswith("__") or k.lower() in _NO_MOSTRAR:
            continue
        salida[k] = v
    return salida


def consultar(capa, x, y):
    """Lista de atributos para la ficha del panel: la unidad en el punto y lo que hay a menos de ~150 m."""
    from . import codigos, kmz_plancha, unidades
    from .servicios import get_json
    j = get_json(capa["url"] + "/query", dict(geometry=f"{x},{y}", geometryType="esriGeometryPoint", inSR="4686",
                                              spatialRel="esriSpatialRelIntersects", outFields="ECG_NUMR_P,ECG_URL_PL",
                                              returnGeometry="false", f="json"))
    planchas = [f.get("attributes", {}) for f in j.get("features", [])]
    if not planchas:
        return []
    punto = QgsGeometry.fromPointXY(QgsPointXY(x, y))
    caja = QgsRectangle(x - RADIO, y - RADIO, x + RADIO, y + RADIO)
    res, sin = [], []
    for p in planchas:
        n = _numero(p.get("ECG_NUMR_P"))
        capas = capas_plancha(n, p.get("ECG_URL_PL"))
        if not capas:
            sin.append(n)
            continue
        cerca = []
        for c in capas:
            if kmz_plancha.parte(c["nombre"]) != capa.get("parte", kmz_plancha.parte(c["nombre"])):
                continue                     # cada entrada del catálogo responde solo por su parte
            cod = codigos.campo_codigo(c["campos"]) if c["tipo"] != "poligono" else None
            for g, atr in c["objetos"]:
                if not g.boundingBox().intersects(caja):
                    continue
                if c["tipo"] == "poligono":
                    if not g.contains(punto):
                        continue
                    s = atr.get("__simbolo", "")
                    nombre, edad = atr.get("__nombre", ""), atr.get("__edad", "")
                    desc = atr.get("Descripción", "") or atr.get("Descripcion", "")
                    nombre2, edad2, origen2, desc2 = unidades.buscar(s, n)
                    origen = "SGC, misma plancha" if nombre else origen2
                    nombre, edad, desc = nombre or nombre2, edad or edad2, desc or desc2
                    if not edad and unidades.edad_por_simbolo(s):
                        edad = unidades.edad_por_simbolo(s) + " (según el símbolo)"
                    ficha = {"__titulo": " – ".join(v for v in (s, nombre) if v) or c["nombre"], "__desc": desc,
                             "Capa": c["nombre"], "Plancha": n, "Edad": edad, "Origen del nombre": origen}
                    ficha.update(_otros(atr, c["campos"]))
                    ficha["Fuente"] = c["fuente"]
                    res.append(ficha)
                else:
                    d = g.distance(punto)
                    if d > RADIO:
                        continue
                    clase = (codigos.describir(atr.get(cod, ""), c["nombre"], c["tipo"]) if cod else "") \
                        or atr.get("Clase", "")
                    ficha = {"__titulo": clase or c["nombre"], "Capa": c["nombre"], "Plancha": n,
                             "Distancia al clic": f"{d * 111000:,.0f} m".replace(",", ".")}
                    if cod and atr.get(cod):
                        ficha["Código del SGC"] = atr[cod]
                    ficha.update(_otros(atr, c["campos"]))
                    ficha["Fuente"] = c["fuente"]
                    cerca.append((d, ficha))
        res += [f for _, f in sorted(cerca, key=lambda t: t[0])[:6]]
    if sin and not res:
        raise RuntimeError(f"la plancha {', '.join(sin)} no tiene mapa editable (KMZ ni geodatabase) que el SGC "
                           f"entregue; use «Planchas geológicas 1:100.000» para ver su mapa en PDF")
    return res
