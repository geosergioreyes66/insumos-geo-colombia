"""Pedidos al archivo del SGC (recordcenter), insistiendo cuando falla.

El 25 de diciembre de 2026 recordcenter respondía «404, no existe» a uno de cada dos pedidos del MISMO archivo: tiene
dos servidores y uno no encuentra los archivos. Repetir el pedido no basta: las descargas corren en segundo plano, ahí
Qt reutiliza la conexión y todos los intentos caen en el mismo servidor (medido: 12 fallos de 12). Por eso cada intento
cierra su conexión, para que el siguiente pueda tocarle al otro."""
import time
from urllib.parse import urlsplit

from qgis.core import QgsNetworkAccessManager
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

INTENTOS = 10                                         # con el fallo de uno de cada dos, casi siempre entra al 2.º o 3.º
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
            time.sleep(0.3)
            if cancelado():
                break
        pedido = QNetworkRequest(QUrl(url))
        if sgc:
            pedido.setRawHeader(b"Connection", b"close")
        rep = QgsNetworkAccessManager.instance().blockingGet(pedido)
        estado = rep.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        datos = bytes(rep.content())
        if estado not in INSISTIR:
            break
        if estado == 404 and _servidor(rep):
            no_existe.add(_servidor(rep))
            if len(no_existe) > 1:                    # los dos servidores dicen que no está: es verdad
                break
    return estado, datos
