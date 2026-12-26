"""Pedidos al archivo del SGC (recordcenter), insistiendo cuando falla.

El 25 de diciembre de 2026 recordcenter respondía «404, no existe» a uno de cada dos pedidos del MISMO archivo: tiene
dos servidores y uno no encuentra los archivos. Repetir el pedido no basta: las descargas corren en segundo plano, ahí
Qt reutiliza la conexión y todos los intentos caen en el mismo servidor (medido: 12 fallos de 12). Por eso, cuando un
pedido falla, se sueltan las conexiones y el siguiente intento puede tocarle al otro. Si sale bien NO se suelta: la
conexión sigue con el servidor bueno y los archivos siguientes entran a la primera. Con una conexión nueva en cada
archivo (25-26 dic), las planchas en geodatabase, que son decenas de archivos, perdían 2 o 3 segundos en cada uno."""
import random
import time
from urllib.parse import urlsplit

from qgis.core import QgsNetworkAccessManager
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

INTENTOS = 12                                         # con el fallo de uno de cada dos, casi siempre entra al 2.º o 3.º
INSISTIR = {None, 0, 404, 500, 502, 503, 504}          # 410 («Request Denied», los .mdb) es una negativa: no se insiste


def _servidor(rep):
    """Cuál de los servidores del SGC respondió: el cuarto grupo de SPRequestGuid (p. ej. «9f2b»); '' si no lo dice."""
    partes = bytes(rep.rawHeader(b"SPRequestGuid")).decode("ascii", "ignore").split("-")
    return partes[3] if len(partes) == 5 else ""


def pedir(url, cancelado=lambda: False):
    """(estado HTTP o None, bytes). Fuera de recordcenter hace un solo intento."""
    sgc = urlsplit(url).hostname == "recordcenter.sgc.gov.co"
    estado, datos, no_existe = None, b"", set()
    for i in range(INTENTOS if sgc else 1):
        if i:
            QgsNetworkAccessManager.instance().clearConnectionCache()      # deja al servidor que falló
            time.sleep(random.uniform(0.1, 0.9))      # variable: al mismo ritmo que otro, siempre tocaría el malo
            if cancelado():
                break
        rep = QgsNetworkAccessManager.instance().blockingGet(QNetworkRequest(QUrl(url)))
        estado = rep.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        datos = bytes(rep.content())
        if estado not in INSISTIR:
            break
        if estado == 404 and _servidor(rep):
            no_existe.add(_servidor(rep))
            if len(no_existe) > 1:                    # los dos servidores dicen que no está: es verdad
                break
    return estado, datos
