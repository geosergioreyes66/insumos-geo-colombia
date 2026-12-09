"""Aviso de versión nueva (pedido de Sergio, 9 dic 2026): al abrir el panel, el plugin pregunta a GitHub cuál es la
última versión publicada y, si es más nueva que la instalada, muestra arriba del panel una franja con «Descargar».

- Pregunta como mucho una vez al día; el resto del día usa la respuesta guardada en la configuración de QGIS.
- La consulta no bloquea: si no hay internet o GitHub no responde, no se muestra nada.
- «Ahora no» esconde el aviso de esa versión; vuelve a salir cuando haya otra más nueva."""
import datetime
import json
import re

from qgis.core import QgsNetworkAccessManager, QgsSettings
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

REPO = "geosergioreyes66/insumos-geo-colombia"
API_ULTIMA = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGINA_VERSIONES = f"https://github.com/{REPO}/releases/latest"
CLAVE = "insumos_geo/actualizacion/"


def numeros(version):
    """'v1.6.11' -> (1, 6, 11). Lo que no sea número se ignora; sin números, ()."""
    return tuple(int(x) for x in re.findall(r"\d+", str(version or "")))


def es_mas_nueva(publicada, instalada):
    a, b = numeros(publicada), numeros(instalada)
    return bool(a) and bool(b) and a > b


class FranjaActualizacion(QFrame):
    """Franja verde para lo alto del panel. Escondida hasta que GitHub diga que hay una versión más nueva."""

    def __init__(self, instalada, parent=None):
        super().__init__(parent)
        self.instalada = instalada
        self.publicada = None
        self.url = PAGINA_VERSIONES
        self._respuesta = None
        self.setObjectName("franjaActualizacion")
        self.setStyleSheet("QFrame#franjaActualizacion{background:#e6f4ea;border:1px solid #34a853;border-radius:8px;}"
                           "QLabel{background:transparent;border:none;color:#1e4620;}")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(6)
        self.texto = QLabel()
        self.texto.setWordWrap(True)
        self.texto.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.texto)
        fila = QHBoxLayout()
        self.b_bajar = QPushButton("⬇  Descargar la versión nueva")
        self.b_bajar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_bajar.setStyleSheet("QPushButton{background:#34a853;color:white;border:none;border-radius:6px;"
                                   "padding:6px 10px;font-weight:bold;} QPushButton:hover{background:#2d9147;}")
        self.b_bajar.clicked.connect(self._abrir)
        fila.addWidget(self.b_bajar, 1)
        ahora_no = QPushButton("Ahora no")
        ahora_no.setCursor(Qt.CursorShape.PointingHandCursor)
        ahora_no.setToolTip("Esconde este aviso hasta que salga otra versión más nueva.")
        ahora_no.clicked.connect(self._omitir)
        fila.addWidget(ahora_no)
        v.addLayout(fila)
        self.setVisible(False)

    # ------------------------------------------------------------------ revisar
    def revisar(self):
        """Usa la respuesta de hoy si ya se preguntó; si no, pregunta a GitHub sin bloquear QGIS."""
        s = QgsSettings()
        hoy = datetime.date.today().isoformat()
        if s.value(CLAVE + "fecha", "") == hoy and s.value(CLAVE + "version", ""):
            self._mostrar(s.value(CLAVE + "version", ""), s.value(CLAVE + "url", PAGINA_VERSIONES))
            return
        pedido = QNetworkRequest(QUrl(API_ULTIMA))
        pedido.setRawHeader(b"Accept", b"application/vnd.github+json")
        pedido.setRawHeader(b"User-Agent", b"insumos-geo-qgis")
        pedido.setTransferTimeout(10000)
        self._respuesta = QgsNetworkAccessManager.instance().get(pedido)
        self._respuesta.finished.connect(self._llego)

    def _llego(self):
        r, self._respuesta = self._respuesta, None
        if r is None:
            return
        try:
            if r.error() != QNetworkReply.NetworkError.NoError:
                return                                  # sin internet o GitHub caído: no se avisa nada
            datos = json.loads(bytes(r.readAll()).decode("utf-8"))
            version = datos.get("tag_name") or ""
            url = datos.get("html_url") or PAGINA_VERSIONES
        except (ValueError, AttributeError):
            return
        finally:
            r.deleteLater()
        if not numeros(version):
            return
        s = QgsSettings()
        s.setValue(CLAVE + "fecha", datetime.date.today().isoformat())
        s.setValue(CLAVE + "version", version)
        s.setValue(CLAVE + "url", url)
        self._mostrar(version, url)

    # ------------------------------------------------------------------ mostrar
    def _mostrar(self, version, url):
        try:
            self.setVisible(False)
        except RuntimeError:                            # el panel ya se cerró mientras llegaba la respuesta
            return
        if not es_mas_nueva(version, self.instalada):
            return
        if QgsSettings().value(CLAVE + "omitida", "") == version:
            return
        self.publicada, self.url = version, url
        limpia = ".".join(str(n) for n in numeros(version))
        self.texto.setText(f"<b>Hay una versión nueva de Insumos geo Colombia: {limpia}</b> (usted tiene la "
                           f"{self.instalada}).<br><span style='font-size:11px'>Baje el archivo .zip de la página "
                           "que se abre y en QGIS use <i>Complementos → Administrar e instalar complementos → "
                           "Instalar a partir de ZIP</i>. Luego reinicie QGIS.</span>")
        self.b_bajar.setToolTip(url)
        self.setVisible(True)

    def _abrir(self):
        from qgis.PyQt.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(self.url))

    def _omitir(self):
        if self.publicada:
            QgsSettings().setValue(CLAVE + "omitida", self.publicada)
        self.setVisible(False)

    def cancelar(self):
        """Al cerrar el panel: suelta la consulta pendiente."""
        r, self._respuesta = self._respuesta, None
        if r is not None:
            try:
                r.finished.disconnect(self._llego)
                r.abort()
                r.deleteLater()
            except (RuntimeError, TypeError):
                pass
