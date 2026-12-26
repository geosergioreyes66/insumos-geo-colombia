"""Pedidos al archivo del SGC (recordcenter), insistiendo cuando falla.

El 25 de diciembre de 2026 recordcenter respondía «404, no existe» a uno de cada dos pedidos del MISMO archivo (parece
que uno de sus dos servidores no encuentra los archivos). Con un solo intento, el plugin daba por perdida una plancha
que sí está publicada. Aquí se repite el pedido unas veces antes de creerle al servidor."""
import time
from urllib.parse import urlsplit

from qgis.core import QgsNetworkAccessManager
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

INTENTOS = 4                                          # con el fallo de uno de cada dos, el segundo ya entra
INSISTIR = {None, 0, 404, 500, 502, 503, 504}          # 410 («Request Denied», los .mdb) es una negativa: no se insiste


def pedir(url, cancelado=lambda: False):
    """(estado HTTP o None, bytes). Fuera de recordcenter hace un solo intento."""
    veces = INTENTOS if urlsplit(url).hostname == "recordcenter.sgc.gov.co" else 1
    estado, datos = None, b""
    for i in range(veces):
        if i and cancelado():
            break
        rep = QgsNetworkAccessManager.instance().blockingGet(QNetworkRequest(QUrl(url)))
        estado = rep.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        datos = bytes(rep.content())
        if estado not in INSISTIR:
            break
        time.sleep(0.2)
    return estado, datos
