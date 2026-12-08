"""DEM desde teselas .gmg (Global Mapper Grid): descarga, decodifica, arma el mosaico y lo recorta al área."""
import json
import math
import os
import tempfile

import numpy as np
from osgeo import gdal, osr
from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsNetworkAccessManager,
                       QgsProject)
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

from . import gmg

MUNDO = 20037508.342789244
MAX_TESELAS = 36
NODATA = -32768.0


def cache():
    ruta = os.path.join(QgsApplication.qgisSettingsDirPath(), "cache_insumos_geo")
    os.makedirs(ruta, exist_ok=True)
    return ruta


def _bajar(url, ruta):
    if os.path.exists(ruta):
        with open(ruta, "rb") as fh:
            d = fh.read()
        return d or None
    rep = QgsNetworkAccessManager.instance().blockingGet(QNetworkRequest(QUrl(url)))
    estado = rep.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    datos = bytes(rep.content())
    if estado == 404:
        open(ruta, "wb").close()                       # mar o fuera de cobertura: recordarlo
        return None
    if len(datos) < 8 or datos[4:8] != gmg.MARCA:
        raise RuntimeError(f"no se pudo descargar {url} (HTTP {estado})")
    with open(ruta, "wb") as fh:
        fh.write(datos)
    return datos


def teselas(bbox3857, zmin, zmax):
    """El nivel más detallado que no pase de MAX_TESELAS para la caja dada."""
    xmin, ymin, xmax, ymax = bbox3857
    for z in range(zmax, zmin - 1, -1):
        n = 2 ** z
        lado = 2 * MUNDO / n
        tx0, tx1 = max(int((xmin + MUNDO) // lado), 0), min(int((xmax + MUNDO) // lado), n - 1)
        ty0, ty1 = max(int((MUNDO - ymax) // lado), 0), min(int((MUNDO - ymin) // lado), n - 1)
        if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) <= MAX_TESELAS or z == zmin:
            return z, tx0, tx1, ty0, ty1


def armar_dem(dem, area4686, salida, crs_salida, cancelado=lambda: False, progreso=lambda p: None):
    """Genera `salida` (GeoTIFF) recortado al área. Devuelve (nivel, resolución aproximada en m)."""
    a3857 = area4686.__class__(area4686)
    a3857.transform(QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4686"),
                                           QgsCoordinateReferenceSystem("EPSG:3857"), QgsProject.instance()))
    b = a3857.boundingBox()
    z, tx0, tx1, ty0, ty1 = teselas((b.xMinimum(), b.yMinimum(), b.xMaximum(), b.yMaximum()), dem["zmin"], dem["zmax"])
    carpeta = os.path.join(cache(), dem["clave"])
    os.makedirs(carpeta, exist_ok=True)
    grillas, total, hechas = {}, (tx1 - tx0 + 1) * (ty1 - ty0 + 1), 0
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            if cancelado():
                return None
            url = dem["url"].replace("{z}", str(z)).replace("{x}", str(tx)).replace("{y}", str(ty))
            datos = _bajar(url, os.path.join(carpeta, f"{z}_{tx}_{ty}.gmg"))
            if datos:
                grillas[(tx, ty)] = gmg.leer(datos)
            hechas += 1
            progreso(80.0 * hechas / total)
    if not grillas:
        raise RuntimeError(f"{dem['nombre']}: no hay datos en esta zona (mar o fuera de cobertura)")
    puntos = next(iter(grillas.values()))[1]["ancho"]
    paso = puntos - 1
    nx, ny = tx1 - tx0 + 1, ty1 - ty0 + 1
    mos = np.full((ny * paso + 1, nx * paso + 1), np.nan, dtype=np.float32)
    for (tx, ty), (g, c) in grillas.items():
        r0, c0 = (ty - ty0) * paso, (tx - tx0) * paso
        dest = mos[r0:r0 + puntos, c0:c0 + puntos]
        vacio = np.isnan(dest)
        dest[vacio] = g[:dest.shape[0], :dest.shape[1]][vacio]
    lado = 2 * MUNDO / 2 ** z
    d = lado / paso
    mos[np.isnan(mos)] = NODATA
    tmp = os.path.join(tempfile.gettempdir(), f"insumos_dem_{dem['clave']}_3857.tif")
    ds = gdal.GetDriverByName("GTiff").Create(tmp, mos.shape[1], mos.shape[0], 1, gdal.GDT_Float32,
                                               ["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
    ds.SetGeoTransform((-MUNDO + tx0 * lado - d / 2, d, 0, MUNDO - ty0 * lado + d / 2, 0, -d))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(3857)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).SetNoDataValue(NODATA)
    ds.GetRasterBand(1).WriteArray(mos)
    ds = None
    # recorte al área y paso al sistema de salida, a la resolución real del terreno
    corte = os.path.join(tempfile.gettempdir(), f"insumos_corte_{dem['clave']}.geojson")
    with open(corte, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:4686"}},
                   "features": [{"type": "Feature", "properties": {}, "geometry": json.loads(area4686.asJson())}]}, fh)
    lat = math.radians(area4686.centroid().asPoint().y())
    res_m = d * math.cos(lat)                           # el píxel de Web Mercator se encoge con la latitud
    op = dict(format="GTiff", cutlineDSName=corte, cropToCutline=True, dstSRS=crs_salida.toWkt(),
              srcNodata=NODATA, dstNodata=NODATA, resampleAlg="bilinear", multithread=True,
              creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
    if not crs_salida.isGeographic():
        op.update(xRes=res_m, yRes=res_m, targetAlignedPixels=True)
    if os.path.exists(salida):
        os.remove(salida)
    gdal.Warp(salida, tmp, **op)
    r = gdal.Open(salida)
    r.GetRasterBand(1).ComputeStatistics(False)
    r = None
    progreso(100)
    return z, res_m
