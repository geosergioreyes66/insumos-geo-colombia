"""Mapa editable de una plancha 1:100.000 del SGC: el KMZ que el SGC publica en su archivo (recordcenter),
leído como capas vectoriales con sus atributos y sus colores.

El SGC guarda, junto al PDF de la plancha, un KMZ exportado de ArcGIS (…/mapa/OtrosFormatos/GeolPl<n>_ON_SIIG/
KMZ.zip) con una carpeta por capa: unidades geológicas, fallas, pliegues, contactos, datos estructurales, etc.
Cada objeto trae sus atributos en una tablita HTML (Código, Rumbo, Buzamiento…) y su color en el estilo."""
import html
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle

_K = "{http://www.opengis.net/kml/2.2}"

# nombres de carpeta del KMZ -> nombre legible (el KMZ los trae sin tildes)
NOMBRES = {
    "unidades geologicas": "Unidades geológicas", "fallas": "Fallas", "pliegues": "Pliegues",
    "contactos": "Contactos", "lineamientos": "Lineamientos", "isogradas": "Isogradas",
    "datos estructurales": "Datos estructurales", "estaciones de campo": "Estaciones de campo",
    "rasgos geomorfologicos": "Rasgos geomorfológicos",
    # nombres de las planchas de 2010 en adelante (411, 412, 430, 431, 448, 449, 465): sin esto la capa no se
    # reconocía como estructural y sus códigos se leían con la tabla de otros puntos (500000 «diaclasa
    # inclinada» salía como «localidad fosilífera», con su @)
    "datos de medidas de estructuras": "Datos estructurales",
    "rasgos geomorfologicos puntuales": "Rasgos geomorfológicos",
}


_INDICE = None


def indice(numero):
    """Enlaces que el SGC publica de esa plancha según el inventario de recordcenter (planchas_sgc.json):
    {'kmz': url, 'pdf_georref': url}; vacío si no tiene ninguno."""
    global _INDICE
    if _INDICE is None:
        import json
        import os
        try:
            with open(os.path.join(os.path.dirname(__file__), "planchas_sgc.json"), encoding="utf-8") as fh:
                _INDICE = json.load(fh)
        except (OSError, ValueError):
            _INDICE = {}
    return _INDICE.get(str(numero), {})


def pdf_georref_a_tif(pdf, tif, dpi=200):
    """GeoTIFF del PDF georreferenciado del SGC (Origen Nacional), recortado al borde del mapa (NEATLINE)
    y enderezado al norte."""
    from osgeo import gdal
    from .georref_plancha import _SinQuejas
    with _SinQuejas():
        ds = gdal.OpenEx(pdf, gdal.OF_RASTER, open_options=[f"DPI={dpi}"])
        if ds is None or not ds.GetProjection():
            raise RuntimeError("el PDF no trae coordenadas")
        borde = (ds.GetMetadata() or {}).get("NEATLINE")
        op = dict(format="GTiff", dstSRS=ds.GetProjection(), dstAlpha=True, resampleAlg="bilinear",
                  creationOptions=["COMPRESS=DEFLATE", "TILED=YES", "PREDICTOR=2"])
        if borde:
            op.update(cutlineWKT=borde, cutlineSRS=ds.GetProjection(), cropToCutline=True)
        sal = gdal.Warp(tif, ds, **op)
        if sal is None:
            raise RuntimeError("no se pudo pasar el PDF a imagen")
        sal.BuildOverviews("AVERAGE", [2, 4, 8, 16])
        sal = None
        ds = None
    return tif


def url_kmz(url_pdf_mapa, numero):
    """URL del KMZ a partir del enlace al PDF del mapa (misma carpeta del estudio, antes de /mapa/)."""
    u = str(url_pdf_mapa or "").strip().replace("http://", "https://", 1)
    i = u.lower().find("/mapa/")
    if not u.startswith("http") or i < 0:
        return None
    return f"{u[:i]}/mapa/OtrosFormatos/GeolPl{numero}_ON_SIIG/KMZ.zip"


def bajar(url, cancelado=lambda: False):
    """Bytes del KMZ (el SGC lo entrega dentro de un .zip) o None si esa plancha no lo tiene publicado."""
    from .red import pedir
    _, datos = pedir(url, cancelado)
    if not datos.startswith(b"PK"):
        return None
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        kmz = [n for n in z.namelist() if n.lower().endswith(".kmz")]
        if kmz:
            return z.read(kmz[0])
    return datos                       # ya era el KMZ (o un zip con el .kml adentro)


def _kml(ruta_kmz):
    with zipfile.ZipFile(ruta_kmz) as z:
        nombre = next((n for n in z.namelist() if n.lower().endswith(".kml")), None)
        if nombre is None:
            raise RuntimeError("el KMZ no trae ningún .kml")
        return z.read(nombre)


def _color_kml(c):
    """KML guarda el color como aabbggrr; se devuelve #rrggbb."""
    c = (c or "").strip()
    return f"#{c[6:8]}{c[4:6]}{c[2:4]}" if len(c) == 8 else None


def _estilos(doc):
    """{id de estilo: color} con el relleno (polígonos) o el color de línea. Un relleno transparente (alfa menor
    que 0x40, como el blanco «00ffffff» de las planchas 179, 180, 217 y 218) no es color: queda None."""
    col = {}
    for s in doc.iter(_K + "Style"):
        relleno = s.findtext(f"{_K}PolyStyle/{_K}color")
        c = relleno or s.findtext(f"{_K}LineStyle/{_K}color")
        if s.get("id") and c:
            transparente = relleno and len(c.strip()) == 8 and int(c.strip()[:2], 16) < 0x40
            col[s.get("id")] = None if transparente else _color_kml(c)
    for m in doc.iter(_K + "StyleMap"):            # estilo normal / resaltado
        for par in m.findall(_K + "Pair"):
            if par.findtext(_K + "key") == "normal":
                ref = (par.findtext(_K + "styleUrl") or "").lstrip("#")
                if m.get("id") and ref in col:
                    col[m.get("id")] = col[ref]
    return col


def _iconos(doc):
    """{id de estilo: ruta del ícono PNG dentro del KMZ}. Cada dato estructural trae su ícono ya girado."""
    ic = {}
    for s in doc.iter(_K + "Style"):
        h = s.findtext(f"{_K}IconStyle/{_K}Icon/{_K}href")
        if s.get("id") and h:
            ic[s.get("id")] = h
    for m in doc.iter(_K + "StyleMap"):
        for par in m.findall(_K + "Pair"):
            if par.findtext(_K + "key") == "normal":
                ref = (par.findtext(_K + "styleUrl") or "").lstrip("#")
                if m.get("id") and ref in ic:
                    ic[m.get("id")] = ic[ref]
    return ic


def iconos_a_carpeta(ruta_kmz, hrefs, carpeta):
    """Saca del KMZ los íconos pedidos a 'carpeta'. {href: ruta en disco}."""
    import os
    os.makedirs(carpeta, exist_ok=True)
    rutas = {}
    with zipfile.ZipFile(ruta_kmz) as z:
        nombres = set(z.namelist())
        for h in hrefs:
            if h in nombres:
                destino = os.path.join(carpeta, os.path.basename(h))
                if not os.path.exists(destino):
                    with open(destino, "wb") as fh:
                        fh.write(z.read(h))
                rutas[h] = destino
    return rutas


def _puntos(texto):
    pts = []
    for t in (texto or "").split():
        xyz = t.split(",")
        if len(xyz) >= 2:
            pts.append(QgsPointXY(float(xyz[0]), float(xyz[1])))
    return pts


def _geometria(pm):
    """('poligono'|'linea'|'punto', QgsGeometry en EPSG:4686) de un Placemark, o (None, None)."""
    polis, lineas, puntos = [], [], []
    for p in pm.iter(_K + "Polygon"):
        ext = _puntos(p.findtext(f"{_K}outerBoundaryIs/{_K}LinearRing/{_K}coordinates"))
        if len(ext) >= 4:
            huecos = [_puntos(r.findtext(_K + "coordinates")) for r in p.findall(f"{_K}innerBoundaryIs/{_K}LinearRing")]
            polis.append([ext] + [h for h in huecos if len(h) >= 4])
    for l in pm.iter(_K + "LineString"):
        pts = _puntos(l.findtext(_K + "coordinates"))
        if len(pts) >= 2:
            lineas.append(pts)
    for p in pm.iter(_K + "Point"):
        pts = _puntos(p.findtext(_K + "coordinates"))
        if pts:
            puntos.append(pts[0])
    if polis:
        return "poligono", QgsGeometry.fromMultiPolygonXY(polis)
    if lineas:
        return "linea", QgsGeometry.fromMultiPolylineXY(lineas)
    if puntos:
        return "punto", QgsGeometry.fromMultiPointXY(puntos)
    return None, None


def _atributos(desc):
    """Filas «campo | valor» de la tablita HTML que ArcGIS pone en la descripción."""
    filas = re.findall(r"<tr[^>]*>\s*<td>([^<]*)</td>\s*<td>([^<]*)</td>\s*</tr>", desc or "")
    atr = {}
    for k, v in filas:
        k, v = html.unescape(k).strip(), html.unescape(v).strip()
        if k:
            atr[k] = "" if v.lower() in ("<null>", "null") else v      # ArcGIS escribe «&lt;Null&gt;» si no hay dato
    return atr


def leer(ruta_kmz):
    """Capas del KMZ: lista de dict(nombre, tipo, campos, objetos=[(geom 4686, {campo: texto}, color)]).
    Una carpeta con varios tipos de geometría sale como varias capas."""
    doc = ET.fromstring(_kml(ruta_kmz))
    colores = _estilos(doc)
    iconos = _iconos(doc)
    capas = {}
    for carpeta in doc.iter(_K + "Folder"):
        nombre_kmz = (carpeta.findtext(_K + "name") or "Capa").strip()
        nombre = NOMBRES.get(nombre_kmz.lower(), nombre_kmz)
        for pm in carpeta.findall(_K + "Placemark"):      # solo los de esta carpeta (no los de subcarpetas)
            tipo, g = _geometria(pm)
            if g is None or g.isEmpty():
                continue
            atr = _atributos(pm.findtext(_K + "description"))
            color = colores.get((pm.findtext(_K + "styleUrl") or "").lstrip("#"))
            if tipo == "punto":
                icono = iconos.get((pm.findtext(_K + "styleUrl") or "").lstrip("#"))
                if icono:
                    atr["__icono"] = icono          # interno: no es un campo del SGC
            c = capas.setdefault((nombre, tipo), dict(nombre=nombre, tipo=tipo, campos=[], objetos=[]))
            for k in atr:
                if k not in c["campos"] and not k.startswith("__"):
                    c["campos"].append(k)
            c["objetos"].append((g, atr, color))
    salida = list(capas.values())
    tipos_por_nombre = {}
    for c in salida:
        tipos_por_nombre.setdefault(c["nombre"], []).append(c["tipo"])
    for c in salida:                                  # «Isogradas (líneas)» solo si la carpeta mezcla tipos
        if len(tipos_por_nombre[c["nombre"]]) > 1:
            c["nombre"] += {"poligono": " (polígonos)", "linea": " (líneas)", "punto": " (puntos)"}[c["tipo"]]
    return salida


RES_MIN_DIBUJO = 4.5e-5   # grados por píxel (~5 m): las imágenes del KMZ nunca se recortan más finas que esto


def dibujo_sgc(ruta_kmz, area, carpeta, n, sin=("unidades geologicas",), partes=("geologia", "estructural")):
    """Dibujo oficial del SGC que trae el KMZ: ArcGIS exporta cada capa también como imagen PNG transparente
    puesta en su sitio (GroundOverlay «Fallas: Composite»…), con los triángulos, flechas y rayas tal como en el
    mapa impreso. Se guarda cada una como GeoTIFF recortado al área (EPSG:4326 como el KMZ).
    'area': QgsGeometry en EPSG:4686. Devuelve [(nombre de la capa, ruta del tif)]. Las unidades no hacen falta: sus colores ya vienen en vectores."""
    import os
    import time
    from osgeo import gdal
    from .georref_plancha import _SinQuejas
    doc = ET.fromstring(_kml(ruta_kmz))
    salida = []
    with zipfile.ZipFile(ruta_kmz) as z, _SinQuejas():
        for go in doc.iter(_K + "GroundOverlay"):
            nombre_kmz = (go.findtext(_K + "name") or "").split(":")[0].strip()
            if nombre_kmz.lower() in sin or nombre_kmz.lower() not in NOMBRES:   # p. ej. «GeolPl97»: el mapa entero
                continue
            if parte(nombre_kmz) not in partes:      # solo las imágenes de la parte pedida: recortarlas es lo lento
                continue
            href = go.findtext(f"{_K}Icon/{_K}href") or ""
            caja = go.find(_K + "LatLonBox")
            if not href or caja is None or href not in z.namelist():
                continue
            o, s, e, nn = (float(caja.findtext(_K + k)) for k in ("west", "south", "east", "north"))
            if not area.intersects(QgsGeometry.fromRect(QgsRectangle(o, s, e, nn))):
                continue
            mem = f"/vsimem/dibujo_{n}_{len(salida)}.png"
            gdal.FileFromMemBuffer(mem, z.read(href))
            try:
                ds = gdal.Translate("", mem, format="VRT", outputBounds=[o, nn, e, s], outputSRS="EPSG:4326")
                if ds is None:
                    continue
                nombre = NOMBRES.get(nombre_kmz.lower(), nombre_kmz)
                tif = os.path.join(carpeta, f"plancha_{n}_dibujo_{tabla(nombre)}.tif")
                if os.path.exists(tif):
                    try:
                        os.remove(tif)
                    except OSError:                   # abierto en QGIS: otro nombre
                        tif = tif[:-4] + f"_{int(time.time())}.tif"
                alfa = ds.GetRasterBand(ds.RasterCount).GetColorInterpretation() == gdal.GCI_AlphaBand
                # Solo el pedazo común entre la imagen y el área: con cropToCutline la salida tomaba toda el área
                # (12 planchas) a la resolución de la imagen. Y nunca más fino que ~5 m: la 430 trae «Rasgos
                # geomorfológicos» de 1 km en 4096 px (0,3 m/px) y salía un TIFF de 700.000 × 540.000 px.
                ca = area.boundingBox()
                x0, x1 = max(o, ca.xMinimum()), min(e, ca.xMaximum())
                y0, y1 = max(s, ca.yMinimum()), min(nn, ca.yMaximum())
                if x0 >= x1 or y0 >= y1:
                    continue
                rx = max((e - o) / ds.RasterXSize, RES_MIN_DIBUJO)
                ry = max((nn - s) / ds.RasterYSize, RES_MIN_DIBUJO)
                sal = gdal.Warp(tif, ds, format="GTiff", dstSRS="EPSG:4326", cutlineWKT=area.asWkt(),
                                cutlineSRS="EPSG:4686", outputBounds=[x0, y0, x1, y1], xRes=rx, yRes=ry,
                                dstAlpha=not alfa, resampleAlg="near",
                                creationOptions=["COMPRESS=DEFLATE", "TILED=YES"])
                if sal is None:
                    continue
                sal.BuildOverviews("NEAREST", [2, 4, 8])
                sal = None
                ds = None
                salida.append((nombre, tif))
            except RuntimeError:                      # la imagen no toca el área
                continue
            finally:
                gdal.Unlink(mem)
    return salida


def colores_sin_uso(objetos):
    """True si los colores de los polígonos del KMZ no dicen nada: la mayoría sin color (relleno transparente) o
    todos del mismo color (la 172 pinta sus 549 unidades de lila #ddc6f5)."""
    colores = [c for _, _, c in objetos if c]
    return len(objetos) >= 3 and (len(colores) < 0.5 * len(objetos) or len(set(colores)) <= 1)


def colores_desde_imagen(ruta_kmz, objetos, area=None, muestras=25):
    """Pone a cada polígono el color que tiene en la imagen del mapa que trae el KMZ (GroundOverlay
    «Unidades geologicas: Composite» o «GeolPl172: Composite», con los colores verdaderos del SGC): el color que
    más se repite entre 'muestras' puntos al azar dentro del polígono (así no cuentan los rótulos ni los
    contactos). Se usa la imagen más llena (la de las unidades cubre casi toda la plancha; las de contactos y
    fallas son rayas). 'objetos': [(geom 4686, atr, color)]; se cambian en su sitio. 'area': solo los que la
    tocan. Devuelve cuántos polígonos tomaron color."""
    import collections
    from osgeo import gdal
    from .georref_plancha import _SinQuejas
    doc = ET.fromstring(_kml(ruta_kmz))
    mejor = None
    with zipfile.ZipFile(ruta_kmz) as z, _SinQuejas():
        for i, go in enumerate(doc.iter(_K + "GroundOverlay")):
            href = go.findtext(f"{_K}Icon/{_K}href") or ""
            caja = go.find(_K + "LatLonBox")
            if not href or caja is None or href not in z.namelist():
                continue
            mem = f"/vsimem/unidades_{i}.png"
            gdal.FileFromMemBuffer(mem, z.read(href))
            try:
                ds = gdal.Open(mem)
                if ds is None or ds.RasterCount < 3:
                    continue
                a = ds.ReadAsArray()
            finally:
                ds = None
                gdal.Unlink(mem)
            lleno = (a[3] > 200).mean() if a.shape[0] == 4 else 1.0
            if lleno > 0.3 and (mejor is None or lleno > mejor[0]):
                mejor = (lleno, a, tuple(float(caja.findtext(_K + k)) for k in ("west", "south", "east", "north")))
    if mejor is None:
        return 0
    _, a, (o, s, e, nn) = mejor
    alto, ancho = a.shape[1], a.shape[2]
    caja_area = area.boundingBox() if area is not None else None
    puestos = 0
    for k, (g, atr, _) in enumerate(objetos):
        if caja_area is not None and not g.boundingBox().intersects(caja_area):
            continue
        try:
            pts = [g.pointOnSurface().asPoint()] + list(g.randomPointsInPolygon(muestras, k + 1))
        except Exception:
            continue
        conteo = collections.Counter()
        for p in pts:
            col, fil = int((p.x() - o) / (e - o) * ancho), int((nn - p.y()) / (nn - s) * alto)
            if 0 <= col < ancho and 0 <= fil < alto and (a.shape[0] < 4 or a[3, fil, col] > 200):
                conteo[(int(a[0, fil, col]), int(a[1, fil, col]), int(a[2, fil, col]))] += 1
        if conteo:
            r, v, b = conteo.most_common(1)[0][0]
            objetos[k] = (g, atr, f"#{r:02x}{v:02x}{b:02x}")
            puestos += 1
    return puestos


def colores_grises(objetos):
    """True si casi todos los polígonos quedaron en gris (R = G = B): en la 194, 212 y 213 la imagen «Composite»
    del KMZ está en grises (#828282, #e4e4df) y no trae los colores del mapa."""
    colores = [c for _, _, c in objetos if c and len(c) == 7]
    if not colores:
        return True
    grises = sum(1 for c in colores if max(int(c[i:i + 2], 16) for i in (1, 3, 5)) -
                 min(int(c[i:i + 2], 16) for i in (1, 3, 5)) < 12)
    return grises >= 0.7 * len(colores)


def colores_desde_tif(tif, objetos, area=None, muestras=25):
    """Como colores_desde_imagen, pero con el mapa en PDF de la plancha ya puesto en su sitio (GeoTIFF): el color
    que más se repite entre 'muestras' puntos al azar dentro de cada polígono, sin los píxeles casi negros (rótulos,
    contactos, rayados). 'objetos': [(geom 4686, atr, color)]; se cambian en su sitio. Devuelve cuántos tomaron color."""
    import collections
    from osgeo import gdal
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY, QgsProject
    ds = gdal.Open(tif)
    if ds is None or ds.RasterCount < 3:
        return 0
    gt, ancho0, alto0 = ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize
    f = max(1, -(-max(ancho0, alto0) // 4000))          # a lo sumo 4000 px de lado en memoria
    a = ds.ReadAsArray(buf_xsize=ancho0 // f, buf_ysize=alto0 // f)
    crs = QgsCoordinateReferenceSystem.fromWkt(ds.GetProjection())
    ds = None
    tr = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4686"), crs, QgsProject.instance())
    alto, ancho = a.shape[1], a.shape[2]
    caja_area = area.boundingBox() if area is not None else None
    puestos = 0
    for k, (g, atr, _) in enumerate(objetos):
        if caja_area is not None and not g.boundingBox().intersects(caja_area):
            continue
        try:
            pts = [g.pointOnSurface().asPoint()] + list(g.randomPointsInPolygon(muestras, k + 1))
        except Exception:
            continue
        conteo = collections.Counter()
        for p in pts:
            q = tr.transform(QgsPointXY(p))
            col, fil = int((q.x() - gt[0]) / gt[1] / f), int((q.y() - gt[3]) / gt[5] / f)
            if not (0 <= col < ancho and 0 <= fil < alto) or (a.shape[0] >= 4 and a[3, fil, col] < 200):
                continue
            rgb = (int(a[0, fil, col]), int(a[1, fil, col]), int(a[2, fil, col]))
            if max(rgb) < 70:
                continue                                  # negro: letras y líneas, no el relleno
            conteo[rgb] += 1
        if conteo:
            r, v, b = conteo.most_common(1)[0][0]
            objetos[k] = (g, atr, f"#{r:02x}{v:02x}{b:02x}")
            puestos += 1
    return puestos


_CAMPOS_NOMBRE = ("nombreug", "nombre", "formación", "formacion", "unidad", "descripción", "descripcion")


def _norm(s):
    return re.sub(r"\s+", "", s or "").lower()


def marcar_unidades(objetos):
    """En los polígonos de unidades del KMZ, anota en cada atr '__simbolo' y, si lo trae, '__nombre' y '__edad'.
    El campo del símbolo cambia de una plancha a otra («Código», «Símbolo UG», «COD» y hasta «Nombre UG», que a
    veces guarda el símbolo): es el que define el color, con varios valores y casi siempre un color por valor."""
    import collections
    campos = collections.Counter(k for _, atr, _ in objetos for k in atr)
    mejor, puntaje = None, -1.0
    for campo in campos:
        por_valor = collections.defaultdict(collections.Counter)
        for _, atr, color in objetos:
            v = atr.get(campo, "")
            if v and color:
                por_valor[v][color] += 1
        if len(por_valor) < 2 or all(re.fullmatch(r"[\d.,\-]+", v) for v in por_valor):
            continue
        total = sum(sum(c.values()) for c in por_valor.values())
        p = sum(c.most_common(1)[0][1] for c in por_valor.values()) / total
        # el símbolo lo traen (casi) todos los polígonos: en la 99, «Formación» solo está llena en 10 de 75, un
        # polígono por valor (acuerdo perfecto), y ganaba a «Código» (Qt, K2l…, en los 75); 65 quedaban sin símbolo
        p *= sum(1 for _, atr, _ in objetos if atr.get(campo, "")) / len(objetos)
        p -= 0.5 if len(por_valor) > 0.8 * len(objetos) else 0          # casi un valor por objeto: es un id
        if p > puntaje:
            mejor, puntaje = campo, p
    if mejor is None:
        # sin colores (la 212: relleno transparente y la imagen casi vacía) no se puede ver cuál campo da el color:
        # el primero, por nombre, que tenga valores cortos y sin espacios, como un símbolo («Qtp», «K1u»)
        for nombre in ("simboloug", "simbolo", "símboloug", "símbolo", "nombreug", "codigo", "código", "cod", "ug",
                       "unidad"):                                 # «Unidad»: la 159 («Qp», «Qac»)
            campo = next((k for k in campos if _norm(k) == nombre), None)
            valores = [atr.get(campo, "").strip() for _, atr, _ in objetos] if campo else []
            if any(valores) and all(len(v) <= 12 and " " not in v and not re.fullmatch(r"[\d.,\-]+", v)
                                    for v in valores if v not in ("", "0")):
                mejor = campo
                break
    if mejor is None:
        return
    for _, atr, _ in objetos:
        s = atr.get(mejor, "").strip()
        s = "" if s == "0" else s                 # la 36 y la 37 ponen «0» a lo que quedó sin unidad (agua)
        atr["__simbolo"] = s
        for k, v in atr.items():
            if k != mejor and not k.startswith("__") and _norm(k) in _CAMPOS_NOMBRE and v and \
                    _norm(v) != _norm(s) and re.search(r"[a-záéíóúñ]{4,}", v):
                atr["__nombre"] = v.strip()
                break
        edad = next((v for k, v in atr.items() if _norm(k) == "edad" and v), "")
        if edad:
            atr["__edad"] = edad.strip()


def es_numero(v):
    try:
        float(str(v).replace(",", "."))
        return True
    except ValueError:
        return False


_ESTRUCTURAL = ("falla", "pliegue", "lineamiento", "estructural", "diaclasa", "foliacion", "estratificacion",
                "lineacion", "esquistosidad", "clivaje", "fractura", "cizalla", "buzamiento", "anticlinal",
                "sinclinal")


def parte(nombre):
    """'estructural' (fallas, pliegues, lineamientos, datos estructurales, diaclasas, foliaciones…) o 'geologia'
    (unidades, contactos, diques, estaciones, minería, dataciones, geomorfología…). Sergio pidió (8 dic 2026)
    bajar la parte estructural aparte y solo cuando la marque."""
    t = tabla(nombre)
    return "estructural" if any(p in t for p in _ESTRUCTURAL) else "geologia"


def tabla(nombre):
    """Nombre de tabla para el GeoPackage: «Unidades geológicas» -> unidades_geologicas."""
    t = nombre.lower()
    for a, b in zip("áéíóúñü", "aeiounu"):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")
