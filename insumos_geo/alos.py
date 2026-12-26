"""ALOS PALSAR 12,5 m (producto RTC_HI_RES de la Alaska Satellite Facility, ASF): buscar escenas, bajar y recortar.

- Buscar no pide cuenta (api.daac.asf.alaska.edu). Bajar sí: cada usuario usa su cuenta gratuita de NASA Earthdata.
- La clave solo se manda a urs.earthdata.nasa.gov (la página de ingreso de la NASA), nunca a otro servidor.
- El zip de cada escena pesa entre 230 y 340 MB. Si el servidor deja leer por pedazos se bajan solo los archivos
  pedidos (p. ej. el DEM); si no, se baja el zip completo, se sacan y se borra.
- El .dem.tif NO es un DEM nuevo de 12,5 m: fuera de Norteamérica es el SRTM de 30 m remuestreado, y la ASF pasó a
  alturas elipsoidales los DEM que venían en EGM96 («RTC product guide», rev. 1.2, 2015, p. 6). Por eso aquí se puede
  devolver a alturas sobre el geoide EGM96, que son las del SRTM.
"""
import datetime
import http.cookiejar
import io
import json
import math
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from urllib.parse import urlencode

import numpy as np
from osgeo import gdal
from qgis.core import QgsGeometry, QgsNetworkAccessManager, QgsTask
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

from . import temporal
from .dem import cache

BUSCADOR = "https://api.daac.asf.alaska.edu/services/search/param"
INGRESO = "https://urs.earthdata.nasa.gov"            # único servidor que recibe el usuario y la clave
GEOIDE = "https://cdn.proj.org/us_nga_egm96_15.tif"   # ondulación del geoide EGM96, cada 15'
RES = 12.5
NODATA = -32768.0
TROZO = 1 << 20
MAX_ESCENAS = 250


class ErrorAlos(RuntimeError):
    pass


# ================================================================== buscar
def _wkt_busqueda(area4686):
    """Contorno sencillo del área (la búsqueda va en la dirección web y no puede ser muy larga)."""
    g = area4686.convexHull()
    if len(g.asWkt(4)) > 1500:
        g = QgsGeometry.fromRect(area4686.boundingBox())
    return g.asWkt(5)


def _descargar_json(url):
    pedido = QNetworkRequest(QUrl(url))
    pedido.setTransferTimeout(60000)
    rep = QgsNetworkAccessManager.instance().blockingGet(pedido)
    estado = rep.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    datos = bytes(rep.content())
    if estado != 200:
        raise ErrorAlos(f"el buscador de la ASF no respondió (HTTP {estado or 'sin conexión'})")
    try:
        return json.loads(datos.decode("utf-8"))
    except ValueError:
        raise ErrorAlos("el buscador de la ASF devolvió algo que no se pudo leer")


def leer_escenas(j, area4686):
    """Lista de escenas (dict) con el porcentaje del área que cubre cada una, de la más reciente a la más vieja."""
    from osgeo import ogr
    total = area4686.area()
    escenas = []
    for f in j.get("features", []):
        p = f["properties"]
        if not str(p.get("url") or "").lower().endswith(".zip"):
            continue
        huella = QgsGeometry.fromWkt(ogr.CreateGeometryFromJson(json.dumps(f["geometry"])).ExportToWkt())
        comun = huella.intersection(area4686)
        cubre = comun.area() / total if total > 0 and not comun.isEmpty() else 0.0
        if cubre <= 0:
            continue
        vistas = [b for b in (p.get("browse") or []) if str(b).startswith("https://")]
        escenas.append(dict(nombre=os.path.splitext(p["fileName"])[0], url=p["url"], fecha=str(p["startTime"])[:10],
                            modo=p.get("beamModeType") or "", pol=p.get("polarization") or "",
                            sentido=p.get("flightDirection") or "", orbita=p.get("pathNumber"),
                            cuadro=p.get("frameNumber"), bytes=int(p.get("bytes") or 0), huella=huella,
                            cubre=min(cubre, 1.0), vista=vistas[-1] if vistas else ""))
    escenas.sort(key=lambda e: e["fecha"], reverse=True)
    return escenas


def buscar(area4686):
    q = urlencode({"platform": "ALOS", "processingLevel": "RTC_HI_RES", "intersectsWith": _wkt_busqueda(area4686),
                   "maxResults": MAX_ESCENAS, "output": "geojson"})
    return leer_escenas(_descargar_json(f"{BUSCADOR}?{q}"), area4686)


def sugerir(escenas, area4686):
    """Nombres de las menos escenas que cubren el área: cada vez la que más cubre de lo que falta; si empatan
    (menos de 2 % de diferencia), primero HH+HV y luego la más reciente."""
    falta, total, elegidas = QgsGeometry(area4686), area4686.area(), []
    quedan = list(escenas)
    while quedan and total > 0 and falta.area() / total > 0.001:
        aporte = [(falta.intersection(e["huella"]).area() / total, e) for e in quedan]
        mejor = max(a for a, _ in aporte)
        if mejor < 0.001:
            break
        e = max((e for a, e in aporte if a >= mejor - 0.02), key=lambda e: (e["pol"] == "HH+HV", e["fecha"]))
        elegidas.append(e["nombre"])
        quedan.remove(e)
        falta = falta.difference(e["huella"])
        if falta.isEmpty():
            break
    return elegidas


def cobertura(escenas, area4686):
    """Fracción del área que cubren juntas estas escenas."""
    if not escenas or area4686.area() <= 0:
        return 0.0
    u = QgsGeometry.unaryUnion([e["huella"] for e in escenas])
    return min(u.intersection(area4686).area() / area4686.area(), 1.0)


# ================================================================== bajar
class Sesion:
    """Conexión con la cuenta de NASA Earthdata. La ASF manda a la NASA a pedir la clave y vuelve con una cookie."""

    def __init__(self, usuario, clave, ingreso=INGRESO):
        claves = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        claves.add_password(None, ingreso, usuario, clave)         # solo para ese servidor
        self.abridor = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPBasicAuthHandler(claves))
        self.abridor.addheaders = [("User-Agent", "insumos-geo-qgis")]

    def abrir(self, url, rango=None):
        pedido = urllib.request.Request(url)
        if rango:
            pedido.add_header("Range", f"bytes={rango[0]}-{rango[1]}")
        try:
            r = self.abridor.open(pedido, timeout=90)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise ErrorAlos("la NASA no aceptó el usuario o la clave de Earthdata")
            if e.code == 403:
                raise ErrorAlos("la cuenta entró, pero falta aceptar las condiciones de la ASF: abra una escena con "
                                "«Bajar en el navegador», entre con su cuenta, acepte y vuelva a intentar")
            raise ErrorAlos(f"el servidor respondió HTTP {e.code}")
        except (urllib.error.URLError, OSError) as e:
            raise ErrorAlos(f"no hubo conexión con el servidor ({getattr(e, 'reason', e)})")
        if "text/html" in (r.headers.get("Content-Type") or ""):
            r.close()
            raise ErrorAlos("en vez de la escena llegó una página web: abra una escena con «Bajar en el navegador», "
                            "entre con su cuenta, acepte las condiciones de la ASF y vuelva a intentar")
        return r


class _PorPedazos(io.RawIOBase):
    """El zip remoto como archivo de solo lectura, pidiendo al servidor únicamente los pedazos que se leen."""
    BLOQUE = 4 * TROZO

    def __init__(self, sesion, url, tamano, avisar, cancelado):
        super().__init__()
        self.sesion, self.url, self.tamano = sesion, url, tamano
        self.avisar, self.cancelado = avisar, cancelado
        self.pos, self.ini, self.buf = 0, 0, b""

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, d, desde=0):
        self.pos = d + (0 if desde == 0 else self.pos if desde == 1 else self.tamano)
        return self.pos

    def readinto(self, destino):
        if self.pos >= self.tamano:
            return 0
        if not self.ini <= self.pos < self.ini + len(self.buf):
            if self.cancelado():
                raise ErrorAlos("cancelado")
            fin = min(self.pos + self.BLOQUE, self.tamano) - 1
            r = self.sesion.abrir(self.url, (self.pos, fin))
            with r:
                if r.status != 206:
                    raise ErrorAlos("el servidor dejó de entregar por pedazos")
                self.buf = r.read()
            if len(self.buf) != fin - self.pos + 1:
                raise ErrorAlos("se cortó la descarga")
            self.ini = self.pos
            self.avisar(len(self.buf))
        d = self.pos - self.ini
        n = min(len(destino), len(self.buf) - d)
        destino[:n] = self.buf[d:d + n]
        self.pos += n
        return n


def _sufijo(que):
    return ".dem.tif" if que == "DEM" else f"_{que}.tif"


def _miembro(z, que):
    return next((i for i in z.infolist() if i.filename.lower().endswith(_sufijo(que).lower())), None)


def _sacar(z, nombre, pedidos, carpeta, cancelado):
    """Saca del zip los archivos pedidos. zipfile comprueba el CRC al llegar al final de cada uno."""
    listos = {}
    for que in pedidos:
        m = _miembro(z, que)
        if m is None:
            continue                                      # p. ej. HV en una escena que solo tiene HH
        ruta = os.path.join(carpeta, nombre + _sufijo(que))
        parcial = ruta + ".parte"
        with z.open(m) as ent, open(parcial, "wb") as sal:
            while True:
                if cancelado():
                    raise ErrorAlos("cancelado")
                d = ent.read(TROZO)
                if not d:
                    break
                sal.write(d)
        os.replace(parcial, ruta)
        listos[que] = ruta
    return listos


def traer(escena, pedidos, sesion, avanzar=lambda f: None, cancelado=lambda: False):
    """Deja en la carpeta temporal los GeoTIFF pedidos ('DEM', 'HH', 'HV') de la escena. Devuelve {pedido: ruta}."""
    carpeta = temporal.escenas()
    nombre = escena["nombre"]
    listos = {q: os.path.join(carpeta, nombre + _sufijo(q)) for q in pedidos}
    listos = {q: r for q, r in listos.items() if os.path.exists(r)}
    faltan = [q for q in pedidos if q not in listos and not (q == "HV" and escena["pol"] == "HH")]
    if not faltan:
        avanzar(1.0)
        return listos
    if sesion is None:
        raise ErrorAlos("falta la cuenta de NASA Earthdata")
    # ¿deja leer por pedazos?
    r = sesion.abrir(escena["url"], (0, 0))
    with r:
        m = re.search(r"/(\d+)$", r.headers.get("Content-Range") or "")
        if r.status == 206 and m:
            tamano, por_pedazos = int(m.group(1)), True
        else:
            tamano, por_pedazos = int(r.headers.get("Content-Length") or escena["bytes"] or 0), False
    hecho = [0]
    if por_pedazos:
        espera = [tamano]

        def avisar(n):
            hecho[0] += n
            avanzar(min(hecho[0] / max(espera[0], 1), 0.99))

        remoto = io.BufferedReader(_PorPedazos(sesion, escena["url"], tamano, avisar, cancelado), TROZO)
        with zipfile.ZipFile(remoto) as z:
            espera[0] = hecho[0] + sum(_miembro(z, q).compress_size for q in faltan if _miembro(z, q))
            listos.update(_sacar(z, nombre, faltan, carpeta, cancelado))
    else:
        zip_local = os.path.join(carpeta, nombre + ".zip.parte")
        try:
            with sesion.abrir(escena["url"]) as r, open(zip_local, "wb") as sal:
                while True:
                    if cancelado():
                        raise ErrorAlos("cancelado")
                    d = r.read(TROZO)
                    if not d:
                        break
                    sal.write(d)
                    hecho[0] += len(d)
                    avanzar(min(hecho[0] / max(tamano, 1), 0.99))
            if tamano and hecho[0] != tamano:
                raise ErrorAlos("se cortó la descarga")
            with zipfile.ZipFile(zip_local) as z:
                listos.update(_sacar(z, nombre, faltan, carpeta, cancelado))
        finally:
            if os.path.exists(zip_local):
                os.remove(zip_local)
    avanzar(1.0)
    return listos


def usar_zip(ruta_zip, pedidos, cancelado=lambda: False):
    """Un zip que el usuario ya bajó con el navegador: saca a la carpeta temporal los archivos pedidos."""
    nombre = os.path.splitext(os.path.basename(ruta_zip))[0]
    m = re.match(r"(AP_\d+_[A-Z]+_F\d+_RT1)", nombre)
    if not m:
        raise ErrorAlos(f"«{os.path.basename(ruta_zip)}» no parece una escena ALOS PALSAR RTC (AP_…_RT1.zip)")
    carpeta = temporal.escenas()
    with zipfile.ZipFile(ruta_zip) as z:
        return m.group(1), _sacar(z, m.group(1), pedidos, carpeta, cancelado)


# ================================================================== recortar
def _corte(area4686):
    ruta = os.path.join(tempfile.gettempdir(), "insumos_corte_alos.geojson")
    with open(ruta, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:4686"}},
                   "features": [{"type": "Feature", "properties": {},
                                 "geometry": json.loads(area4686.asJson())}]}, fh)
    return ruta


def _vacio(ruta, radar):
    """Valor que significa «sin dato». En el radar es 0. En el DEM, el que declare el archivo; si no declara, 0 solo
    si las cuatro esquinas son 0 (relleno): en La Mojana 0 m puede ser una altura elipsoidal de verdad."""
    ds = gdal.Open(ruta)
    b = ds.GetRasterBand(1)
    v = b.GetNoDataValue()
    if v is None and radar:
        v = 0
    elif v is None:
        nx, ny = ds.RasterXSize - 1, ds.RasterYSize - 1
        if all(float(b.ReadAsArray(x, y, 1, 1)[0, 0]) == 0 for x in (0, nx) for y in (0, ny)):
            v = 0
    b = ds = None
    return v


def _quitar_anterior(ruta, espera=8.0):
    """Borra el archivo que se va a reemplazar. Recién quitada la capa del mapa, QGIS puede tardar un momento en
    soltarlo y Windows no deja borrarlo mientras tanto: se espera un poco antes de darlo por ocupado."""
    fin = time.monotonic() + espera
    while os.path.exists(ruta):
        try:
            os.remove(ruta)
        except PermissionError:
            if time.monotonic() > fin:
                raise ErrorAlos(f"«{os.path.basename(ruta)}» está abierto en otro programa o en otra ventana de QGIS; "
                                "ciérrelo o escoja otro nombre") from None
            time.sleep(0.25)


def recortar(rutas, area4686, salida, crs_salida, radar, progreso=None):
    """Une las escenas y las recorta al área, a 12,5 m, en el sistema de salida."""
    op = dict(format="GTiff", cutlineDSName=_corte(area4686), cropToCutline=True, dstSRS=crs_salida.toWkt(),
              dstNodata=NODATA, outputType=gdal.GDT_Float32, resampleAlg="bilinear", multithread=True,
              xRes=RES, yRes=RES, targetAlignedPixels=True, callback=progreso,
              creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES", "BIGTIFF=IF_SAFER"])
    fuentes = []
    for i, r in enumerate(rutas):                         # cada escena con su propio «sin dato»
        vrt = f"/vsimem/insumos_alos_{os.getpid()}_{i}.vrt"
        v = _vacio(r, radar)
        gdal.Translate(vrt, r, format="VRT", **({} if v is None else {"noData": v})).FlushCache()
        fuentes.append(vrt)
    _quitar_anterior(salida)
    try:
        ds = gdal.Warp(salida, fuentes, **op)
        if ds is None:
            raise ErrorAlos("no se pudo recortar la escena al área")
        ds = None
    finally:
        for v in fuentes:
            gdal.Unlink(v)
    ds = gdal.Open(salida, gdal.GA_Update)
    b = ds.GetRasterBand(1)
    if not np.any(b.ReadAsArray(buf_xsize=min(ds.RasterXSize, 600), buf_ysize=min(ds.RasterYSize, 600)) != NODATA):
        b = ds = None
        os.remove(salida)
        raise ErrorAlos("la escena no tiene datos dentro del área (cae en el borde)")
    b.ComputeStatistics(False)
    b = ds = None
    return salida


def _geoide():
    ruta = os.path.join(cache(), "us_nga_egm96_15.tif")
    if not os.path.exists(ruta):
        rep = QgsNetworkAccessManager.instance().blockingGet(QNetworkRequest(QUrl(GEOIDE)))
        datos = bytes(rep.content())
        if datos[:4] not in (b"II*\0", b"MM\0*"):
            raise ErrorAlos("no se pudo bajar la grilla del geoide EGM96")
        with open(ruta, "wb") as fh:
            fh.write(datos)
    return ruta


def a_nivel_del_mar(tif):
    """Resta la ondulación del geoide EGM96: altura elipsoidal -> altura sobre el nivel del mar. Devuelve la
    ondulación media (m) en la zona."""
    ds = gdal.Open(tif, gdal.GA_Update)
    gt, nx, ny = ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize
    n = gdal.Warp("", _geoide(), format="MEM", dstSRS=ds.GetProjection(), width=nx, height=ny, srcSRS="EPSG:4326",
                  outputBounds=(gt[0], gt[3] + ny * gt[5], gt[0] + nx * gt[1], gt[3]), resampleAlg="bilinear",
                  outputType=gdal.GDT_Float32)
    b, bn = ds.GetRasterBand(1), n.GetRasterBand(1)
    suma, cuenta = 0.0, 0
    for y in range(0, ny, 512):                           # por franjas, para no llenar la memoria
        alto = min(512, ny - y)
        h, ond = b.ReadAsArray(0, y, nx, alto), bn.ReadAsArray(0, y, nx, alto)
        bueno = h != NODATA
        h[bueno] -= ond[bueno]
        b.WriteArray(h, 0, y)
        suma, cuenta = suma + float(ond[bueno].sum()), cuenta + int(bueno.sum())
    b.FlushCache()
    b.ComputeStatistics(False)
    b = bn = n = ds = None
    return suma / cuenta if cuenta else math.nan


# ================================================================== tareas de QGIS
class TareaBuscar(QgsTask):
    def __init__(self, area4686, al_terminar):
        super().__init__("Insumos geo: buscar ALOS PALSAR", QgsTask.Flag.CanCancel)
        self.area, self.al_terminar = QgsGeometry(area4686), al_terminar
        self.escenas, self.sugeridas, self.error = [], [], None

    def run(self):
        try:
            self.escenas = buscar(self.area)
            self.sugeridas = sugerir(self.escenas, self.area)
            return True
        except Exception as e:
            self.error = str(e)
            return False

    def finished(self, ok):
        self.al_terminar(self)


class TareaAlos(QgsTask):
    """Baja las escenas y deja: <base>_alos_dem.tif (todas unidas) y <base>_alos_<fecha>_<HH|HV>.tif (por fecha)."""

    def __init__(self, escenas, pedidos, area4686, base, crs_salida, cuenta, nivel_mar, al_terminar, zips=()):
        super().__init__("Insumos geo: descarga ALOS PALSAR", QgsTask.Flag.CanCancel)
        self.escenas, self.pedidos, self.area = list(escenas), list(pedidos), QgsGeometry(area4686)
        self.base, self.crs, self.cuenta = base, crs_salida, cuenta
        self.nivel_mar, self.al_terminar, self.zips = nivel_mar, al_terminar, list(zips)
        self.salidas = []                # (clave, título, ruta, resumen)
        self.errores = []
        self.ondulacion = None

    def run(self):
        try:
            return self._trabajar()
        except Exception as e:
            if not self.isCanceled():
                self.errores.append(str(e))
            return False
        finally:
            self.cuenta = None           # la clave no se queda en la tarea

    def _trabajar(self):
        partes = []                      # (fecha o nombre, {pedido: ruta})
        total = max(len(self.escenas) + len(self.zips), 1)
        for ruta in self.zips:
            nombre, d = usar_zip(ruta, self.pedidos, self.isCanceled)
            partes.append((nombre, nombre, d))
            self.setProgress(80.0 * len(partes) / total)
        sesion = Sesion(*self.cuenta) if self.cuenta else None
        for k, e in enumerate(self.escenas):
            if self.isCanceled():
                return False
            hechas = len(self.zips) + k
            try:
                d = traer(e, self.pedidos, sesion,
                          lambda f, h=hechas: self.setProgress(80.0 * (h + f) / total), self.isCanceled)
            except (ErrorAlos, OSError, zipfile.BadZipFile) as err:
                if self.isCanceled():
                    return False
                self.errores.append(f"{e['fecha']} ({e['nombre']}): {err}")
                if "clave" in str(err) or "condiciones" in str(err):
                    break                # con las demás pasaría lo mismo (y no insistir con una clave mala)
                continue
            partes.append((e["fecha"], e["nombre"], d))
        trabajos = []
        rutas = [d["DEM"] for _, _, d in partes if "DEM" in d]
        if rutas:
            trabajos.append(("DEM", None, rutas))
        for pol in ("HH", "HV"):
            fechas = {}
            for fecha, _, d in partes:
                if pol in d:
                    fechas.setdefault(fecha, []).append(d[pol])
            trabajos += [(pol, f, r) for f, r in sorted(fechas.items())]
        for k, (que, fecha, rutas) in enumerate(trabajos):
            if self.isCanceled():
                return False
            sufijo = "_alos_dem.tif" if que == "DEM" else f"_alos_{fecha.replace('-', '')}_{que}.tif"
            salida = self.base + sufijo
            try:
                recortar(rutas, self.area, salida, self.crs, que != "DEM",
                         lambda *_: 0 if self.isCanceled() else 1)
                if que != "DEM":
                    self.salidas.append((f"alos:{fecha}:{que}", f"ALOS PALSAR {fecha}, radar {que} (12,5 m)", salida,
                                         "Retrodispersión de radar banda L corregida por terreno, en potencia."))
                else:
                    titulo, nota = "ALOS PALSAR, DEM 12,5 m", "Alturas elipsoidales, como las entrega la ASF."
                    if self.nivel_mar:
                        self.ondulacion = a_nivel_del_mar(salida)
                        nota = ("Alturas sobre el geoide EGM96: a las alturas elipsoidales de la ASF se les restó la "
                                f"ondulación del geoide (en promedio {self.ondulacion:.1f} m en esta zona).")
                    else:
                        titulo += " (alturas elipsoidales)"
                    self.salidas.append(("dem:alos", titulo, salida, nota + " Es el SRTM de 30 m remuestreado a 12,5 m "
                                         "por la ASF: no tiene más detalle que el SRTM."))
            except Exception as err:
                if self.isCanceled():
                    return False
                self.errores.append(f"{que}{' ' + fecha if fecha else ''}: {err}")
            self.setProgress(80.0 + 20.0 * (k + 1) / len(trabajos))
        return bool(self.salidas)

    def finished(self, ok):
        self.al_terminar(ok, self)


def resumen_metadatos(titulo, nota, escenas, texto_area):
    fechas = ", ".join(sorted({e["fecha"] for e in escenas})) or "escena bajada por el usuario"
    return (f"{titulo}, recortado a {texto_area}.\n{nota}\nEscenas: {fechas}.\n"
            "Fuente: ALOS PALSAR RTC, © JAXA/METI; procesado por la ASF DAAC (search.asf.alaska.edu).\n"
            f"Descargado el {datetime.date.today().isoformat()} con el aplicativo Insumos geo Colombia.")
