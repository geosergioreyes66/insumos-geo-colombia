"""Mapas que el SGC publica solo como imagen (Atlas Geoquímico, geofísica): se piden UNA vez, recortados al
área, como GeoTIFF de color con su leyenda; el valor de un punto se consulta aparte (identify)."""
import base64
import json
import math
import os
import tempfile

from osgeo import gdal
from qgis.core import QgsNetworkAccessManager
from qgis.PyQt.QtCore import QRectF, Qt, QUrl
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter
from qgis.PyQt.QtNetwork import QNetworkRequest

from .servicios import ErrorServicio, get_json, poligono_esri, post_json

PASO = 0.00025          # tamaño del píxel pedido, en grados (≈28 m): más fino que las grillas del SGC
MAX_LADO = 4000         # los servicios ArcGIS no entregan imágenes más grandes
_leyendas = {}


def _servicio(capa):
    base, cid = capa["url"].rsplit("/", 1)
    return base, cid


def hay_cobertura(capa, area4686):
    """Con el polígono de cobertura del elemento (Atlas Geoquímico) se sabe si hay muestras en el área."""
    if not capa.get("cobertura"):
        return True
    j = post_json(capa["cobertura"] + "/query", {"geometry": poligono_esri(area4686), "geometryType": "esriGeometryPolygon",
                                                 "inSR": "4686", "spatialRel": "esriSpatialRelIntersects",
                                                 "returnCountOnly": "true", "f": "json"})
    return bool(j.get("count"))


def bajar_imagen(capa, area4686, salida, crs_salida):
    """Escribe `salida` (GeoTIFF RGBA recortado al área y en el sistema de salida)."""
    if not hay_cobertura(capa, area4686):
        raise RuntimeError("el atlas no tiene muestras de este elemento en el área")
    base, cid = _servicio(capa)
    b = area4686.boundingBox()
    m = max(b.width(), b.height()) * 0.02 + 0.0005
    xmin, ymin, xmax, ymax = b.xMinimum() - m, b.yMinimum() - m, b.xMaximum() + m, b.yMaximum() + m
    paso = max(PASO, (xmax - xmin) / MAX_LADO, (ymax - ymin) / MAX_LADO)
    w, h = max(2, math.ceil((xmax - xmin) / paso)), max(2, math.ceil((ymax - ymin) / paso))
    j = get_json(base + "/export", {"bbox": f"{xmin},{ymin},{xmax},{ymax}", "bboxSR": "4686", "imageSR": "4686",
                                    "size": f"{w},{h}", "layers": f"show:{cid}", "format": "png32",
                                    "transparent": "true", "dpi": "96", "f": "json"})
    if not j.get("href"):
        raise ErrorServicio("el servicio no entregó la imagen")
    rep = QgsNetworkAccessManager.instance().blockingGet(QNetworkRequest(QUrl(j["href"])))
    datos = bytes(rep.content())
    if not datos.startswith(b"\x89PNG"):
        raise ErrorServicio(f"no se pudo bajar la imagen ({rep.errorString() or 'respuesta vacía'})")
    e = j["extent"]
    tmp = os.path.join(tempfile.gettempdir(), f"insumos_img_{capa['clave']}")
    with open(tmp + ".png", "wb") as fh:
        fh.write(datos)
    gdal.Translate(tmp + ".tif", tmp + ".png", format="GTiff", outputSRS="EPSG:4686",
                   outputBounds=[e["xmin"], e["ymax"], e["xmax"], e["ymin"]])
    corte = tmp + "_corte.geojson"
    with open(corte, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:4686"}},
                   "features": [{"type": "Feature", "properties": {}, "geometry": json.loads(area4686.asJson())}]}, fh)
    if os.path.exists(salida):
        os.remove(salida)
    gdal.Warp(salida, tmp + ".tif", format="GTiff", cutlineDSName=corte, cropToCutline=True,
              dstSRS=crs_salida.toWkt(), srcAlpha=True, dstAlpha=True, resampleAlg="near",
              creationOptions=["COMPRESS=DEFLATE", "TILED=YES"])
    r = gdal.Open(salida)
    alfa = r.GetRasterBand(r.RasterCount).ComputeRasterMinMax(False)[1] if r is not None else 0
    r = None
    if not alfa:
        os.remove(salida)
        raise RuntimeError("sin datos en esta área (el mapa no la cubre)")


def leyenda(capa):
    """[(etiqueta, bytes PNG)] de la leyenda del servicio para esa capa; [] si no tiene una útil."""
    base, cid = _servicio(capa)
    if base not in _leyendas:
        _leyendas[base] = {str(c["layerId"]): c.get("legend", []) for c in get_json(base + "/legend", {"f": "json"}).get("layers", [])}
    filas = [(str(x.get("label", "")).strip(), base64.b64decode(x["imageData"]))
             for x in _leyendas[base].get(cid, []) if x.get("imageData")]
    if not filas or all(e.split(":")[0] in ("Red", "Green", "Blue", "") for e, _ in filas):
        return []                  # imagen RGB sin clases: la leyenda no dice nada
    return filas


def dibujar_leyenda(titulo, filas, ruta):
    """Una imagen PNG con el título y las clases (se usa como leyenda de la capa en QGIS)."""
    alto_fila, ancho = 22, 300
    img = QImage(ancho, 30 + alto_fila * len(filas), QImage.Format.Format_ARGB32)
    img.fill(QColor(255, 255, 255, 0))
    p = QPainter(img)
    f = QFont()
    f.setPointSizeF(8.5)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor(30, 30, 30))
    p.drawText(QRectF(2, 2, ancho - 4, 24), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, titulo)
    f.setBold(False)
    p.setFont(f)
    for k, (etiqueta, png) in enumerate(filas):
        y = 28 + k * alto_fila
        muestra = QImage.fromData(png)
        p.drawImage(QRectF(4, y + 2, 18, 18), muestra)
        p.drawText(QRectF(28, y, ancho - 30, alto_fila), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   etiqueta)
    p.end()
    img.save(ruta, "PNG")
    return ruta


def valor_pixel(capa, x, y):
    """Valor del mapa en el punto (x, y en EPSG:4686). [] si no hay dato."""
    base, cid = _servicio(capa)
    j = get_json(base + "/identify", {"geometry": f"{x},{y}", "geometryType": "esriGeometryPoint", "sr": "4686",
                                      "layers": f"all:{cid}", "tolerance": "1",
                                      "mapExtent": f"{x - 0.01},{y - 0.01},{x + 0.01},{y + 0.01}",
                                      "imageDisplay": "100,100,96", "returnGeometry": "false", "f": "json"})
    for r in j.get("results", []):
        v = (r.get("attributes") or {}).get("Pixel Value")
        try:
            n = float(v)
        except (TypeError, ValueError):
            continue
        dec = 3 if abs(n) < 10 else 1 if abs(n) < 1000 else 0
        texto = f"{n:,.{dec}f}".replace(",", " ").replace(".", ",").replace(" ", ".")
        return [{"Valor": f"{texto} {capa.get('unidad', '')}".strip()}]
    return []
