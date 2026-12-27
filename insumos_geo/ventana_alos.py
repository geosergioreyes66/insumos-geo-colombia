"""Ventana de ALOS PALSAR 12,5 m: lista de escenas del área, qué bajar, cuenta de NASA Earthdata y descarga.

La cuenta la escribe cada usuario. Si marca «Recordar», en Windows queda en el Administrador de credenciales
(credencial.py), que no pide contraseña maestra; en Mac y Linux, en el almacén cifrado de QGIS. Si no la marca, solo dura
mientras la ventana exista. Nunca se escribe en archivos del plugin."""
import glob
import html
import os
import re
from types import SimpleNamespace

from qgis.core import (Qgis, QgsApplication, QgsAuthMethodConfig, QgsContrastEnhancement, QgsCoordinateReferenceSystem,
                       QgsCoordinateTransform, QgsGeometry, QgsLayerMetadata, QgsNetworkAccessManager, QgsProject,
                       QgsRasterLayer, QgsRasterMinMaxOrigin, QgsSettings)
from qgis.gui import QgsFileWidget, QgsPasswordLineEdit, QgsRubberBand
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices, QPixmap
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                                 QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
                                 QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import alos, credencial, temporal
from .servicios import SRC

TITULO = "ALOS PALSAR 12,5 m"
CREAR_CUENTA = "https://urs.earthdata.nasa.gov/users/new"
AJUSTE = "insumos_geo/earthdata_authcfg"
PROP_DEM, PROP_CLAVE = "insumos_geo/dem", "insumos_geo/clave"
COLUMNAS = ("Fecha", "Radar", "Órbita", "Cubre", "Tamaño")
MODOS = {"FBS": "HH", "FBD": "HH + HV", "PLR": "4 polarizaciones"}


# ================================================================== cuenta
def cuenta_guardada():
    """(usuario, clave) o None. Solo una cuenta guardada en el almacén de QGIS puede pedir la contraseña maestra."""
    if credencial.DISPONIBLE:
        cuenta = credencial.leer()
        if cuenta:
            return cuenta
    ident = QgsSettings().value(AJUSTE, "")
    gestor = QgsApplication.authManager()
    if not ident or ident not in gestor.configIds():
        return None
    cfg = QgsAuthMethodConfig()
    r = gestor.loadAuthenticationConfig(ident, cfg, True)
    if isinstance(r, tuple):
        ok, cfg = r[0], r[1]
    else:
        ok = r
    u, c = cfg.config("username"), cfg.config("password")
    return (u, c) if ok and u and c else None


def guardar_cuenta(usuario, clave):
    """True si quedó guardada: en Windows en su Administrador de credenciales; si no, en el almacén de QGIS."""
    olvidar_cuenta()
    if credencial.DISPONIBLE:
        return credencial.guardar(usuario, clave)
    gestor = QgsApplication.authManager()
    if not gestor.setMasterPassword(True):               # QGIS la pide si no está puesta; el usuario puede cancelar
        return False
    cfg = QgsAuthMethodConfig("Basic")
    cfg.setName("NASA Earthdata (Insumos geo Colombia)")
    cfg.setConfig("username", usuario)
    cfg.setConfig("password", clave)
    r = gestor.storeAuthenticationConfig(cfg)
    if isinstance(r, tuple):
        ok, cfg = r[0], r[1]
    else:
        ok = r
    if ok and cfg.id():
        QgsSettings().setValue(AJUSTE, cfg.id())
        return True
    return False


def olvidar_cuenta():
    if credencial.DISPONIBLE:
        credencial.borrar()
    ident = QgsSettings().value(AJUSTE, "")
    if ident:
        gestor = QgsApplication.authManager()
        if ident in gestor.configIds():
            gestor.removeAuthenticationConfig(ident)
        QgsSettings().remove(AJUSTE)


class DialogoCuenta(QDialog):
    def __init__(self, padre=None):
        super().__init__(padre)
        self.setWindowTitle("Cuenta de NASA Earthdata")
        v = QVBoxLayout(self)
        t = QLabel("Para bajar ALOS PALSAR la NASA pide una cuenta gratuita, una por persona. El usuario y la clave solo "
                   "se mandan a <b>urs.earthdata.nasa.gov</b>.<br>"
                   f"<a href='{CREAR_CUENTA}'>Crear la cuenta gratis</a>")
        t.setWordWrap(True)
        t.setOpenExternalLinks(True)
        v.addWidget(t)
        f = QFormLayout()
        self.usuario = QLineEdit()
        self.clave = QgsPasswordLineEdit()
        f.addRow("Usuario:", self.usuario)
        f.addRow("Clave:", self.clave)
        v.addLayout(f)
        self.recordar = QCheckBox("Guardar mi cuenta en este computador y no volver a pedirla" if credencial.DISPONIBLE else
                                  "Recordarla en QGIS (cifrada con la contraseña maestra de QGIS)")
        self.recordar.setChecked(False)                      # el computador puede ser compartido: lo decide el usuario
        if credencial.DISPONIBLE:
            self.recordar.setToolTip("Queda cifrada en el Administrador de credenciales de Windows, con su sesión.\n"
                                     "Para cambiarla o quitarla use el botón «Cuenta NASA…».")
        v.addWidget(self.recordar)
        b = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        b.button(QDialogButtonBox.StandardButton.Ok).setText("Aceptar")
        b.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        b.accepted.connect(self._aceptar)
        b.rejected.connect(self.reject)
        v.addWidget(b)
        self.setMinimumWidth(440)

    def _aceptar(self):
        if self.usuario.text().strip() and self.clave.text():
            self.accept()

    def datos(self):
        return self.usuario.text().strip(), self.clave.text()


# ================================================================== ventana
class VentanaAlos(QDialog):
    def __init__(self, panel):
        super().__init__(panel.iface.mainWindow())
        self.panel, self.iface, self.canvas = panel, panel.iface, panel.canvas
        self.setWindowTitle(TITULO + " (radar y DEM)")
        self.area = None
        self.texto_area = ""
        self.escenas = []
        self.cuenta = None                    # solo en memoria
        self.previas = {}                     # lo temporal ya bajado en esta sesión: {pedido: resultado}
        self.t_buscar = self.t_bajar = None
        self.resp_vista = None
        self.huella = QgsRubberBand(self.canvas, Qgis.GeometryType.Polygon)
        self.huella.setStrokeColor(QColor(230, 120, 0))
        self.huella.setFillColor(QColor(230, 120, 0, 25))
        self.huella.setWidth(2)

        v = QVBoxLayout(self)
        self.estado = QLabel()
        self.estado.setWordWrap(True)
        v.addWidget(self.estado)
        cuerpo = QHBoxLayout()
        self.tabla = QTableWidget(0, len(COLUMNAS))
        self.tabla.setHorizontalHeaderLabels(COLUMNAS)
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.tabla.horizontalHeader().setStretchLastSection(True)
        self.tabla.itemChanged.connect(self._resumen)
        self.tabla.currentCellChanged.connect(lambda f, *_: self._mostrar_escena(f))
        cuerpo.addWidget(self.tabla, 3)
        lado = QVBoxLayout()
        self.vista = QLabel("Toque una escena para ver su imagen aquí y su borde en el mapa.")
        self.vista.setWordWrap(True)
        self.vista.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.vista.setFixedSize(230, 270)
        self.vista.setStyleSheet("border:1px solid palette(mid);")
        lado.addWidget(self.vista)
        self.b_navegador = QPushButton("Bajar en el navegador")
        self.b_navegador.setToolTip("Abre la escena en su navegador. Úselo la primera vez para aceptar las condiciones "
                                    "de la ASF, o si prefiere no escribir la clave en QGIS.")
        self.b_navegador.clicked.connect(self._navegador)
        lado.addWidget(self.b_navegador)
        self.b_zip = QPushButton("Usar un zip ya bajado…")
        self.b_zip.setToolTip("Recorta al área una escena que ya tenga en el computador (AP_…_RT1.zip). No pide cuenta.")
        self.b_zip.clicked.connect(self._usar_zip)
        lado.addWidget(self.b_zip)
        lado.addStretch(1)
        cuerpo.addLayout(lado, 2)
        v.addLayout(cuerpo, 1)

        fila = QHBoxLayout()
        fila.addWidget(QLabel("Qué bajar:"))
        self.c_dem = QCheckBox("DEM 12,5 m")
        self.c_hh = QCheckBox("Radar HH")
        self.c_hv = QCheckBox("Radar HV")
        for c in (self.c_dem, self.c_hh, self.c_hv):
            c.setChecked(True)
            c.toggled.connect(self._resumen)
            fila.addWidget(c)
        fila.addStretch(1)
        v.addLayout(fila)
        self.c_mar = QCheckBox("Pasar el DEM a altura sobre el nivel del mar (geoide EGM96, como el SRTM)")
        self.c_mar.setChecked(True)
        self.c_mar.setToolTip("La ASF entrega alturas elipsoidales. Si la quita, el DEM queda tal como viene.")
        self.c_dem.toggled.connect(self.c_mar.setEnabled)
        v.addWidget(self.c_mar)
        nota = QLabel("Este DEM es el SRTM de 30 m remuestreado a 12,5 m por la ASF: el píxel es más fino, pero no trae "
                      "más detalle del terreno.")
        nota.setWordWrap(True)
        nota.setStyleSheet("color:#8a5a00;")
        v.addWidget(nota)
        self.r_temporal = QRadioButton("Capa temporal: se borra al cerrar QGIS")
        self.r_temporal.setToolTip("Queda en el mapa mientras QGIS esté abierto. Si guarda el proyecto, estas capas no "
                                   "abrirán la próxima vez: para conservarlas use «Guardar en».")
        self.r_temporal.setChecked(True)
        v.addWidget(self.r_temporal)
        fila = QHBoxLayout()
        self.r_guardar = QRadioButton("Guardar en:")
        self.r_guardar.setToolTip("Escoja la carpeta y el nombre. A ese nombre se le agrega qué es: "
                                  "nombre_alos_dem.tif, nombre_alos_fecha_HH.tif…")
        fila.addWidget(self.r_guardar)
        self.destino = QgsFileWidget()
        self.destino.setStorageMode(QgsFileWidget.StorageMode.SaveFile)
        self.destino.setFilter("GeoTIFF (*.tif)")
        self.destino.setDialogTitle("Dónde guardar ALOS PALSAR")
        self.destino.setConfirmOverwrite(False)               # el nombre final es otro: aquí se pregunta al descargar
        self.destino.setFilePath(os.path.splitext(panel.destino.filePath())[0] + ".tif" if panel.destino.filePath() else "")
        self.destino.setEnabled(False)
        self.r_guardar.toggled.connect(self.destino.setEnabled)
        fila.addWidget(self.destino, 1)
        v.addLayout(fila)
        self.resumen = QLabel()
        self.resumen.setWordWrap(True)
        v.addWidget(self.resumen)
        self.progreso = QProgressBar()
        self.progreso.setVisible(False)
        v.addWidget(self.progreso)
        fila = QHBoxLayout()
        self.b_cuenta = QPushButton("Cuenta NASA…")
        self.b_cuenta.clicked.connect(self._pedir_cuenta)
        fila.addWidget(self.b_cuenta)
        fila.addStretch(1)
        self.b_carpeta = QPushButton("Abrir la carpeta")
        self.b_carpeta.setVisible(False)
        self.b_carpeta.clicked.connect(self._abrir_carpeta)
        fila.addWidget(self.b_carpeta)
        self.b_bajar = QPushButton("⬇ Descargar recortado al área")
        self.b_bajar.clicked.connect(self._bajar)
        fila.addWidget(self.b_bajar)
        self.b_cerrar = QPushButton("Cerrar")
        self.b_cerrar.clicked.connect(self._cerrar_o_cancelar)
        fila.addWidget(self.b_cerrar)
        v.addLayout(fila)
        for b in self.findChildren(QPushButton):              # que Enter no pulse un botón sin querer
            b.setAutoDefault(False)
        self.resize(760, 600)

    # ------------------------------------------------------------- buscar
    def buscar(self, area4686, texto):
        if self.t_bajar is not None:
            return
        self.area, self.texto_area = QgsGeometry(area4686), texto
        self.escenas = []
        self.tabla.setRowCount(0)
        self.huella.reset(Qgis.GeometryType.Polygon)
        self.estado.setText(f"Buscando escenas ALOS PALSAR en {texto}…")
        self._resumen()
        self.t_buscar = alos.TareaBuscar(self.area, self._encontradas)
        QgsApplication.taskManager().addTask(self.t_buscar)

    def _encontradas(self, t):
        if t is not self.t_buscar:
            return                                            # respuesta de una búsqueda anterior
        self.t_buscar = None
        if t.error:
            self.estado.setText(f"<span style='color:#a33'>No se pudo buscar: {t.error}</span>")
            return
        self.escenas = t.escenas
        if not self.escenas:
            self.estado.setText("La ASF no tiene escenas ALOS PALSAR de 12,5 m en esta área.")
            return
        self.tabla.blockSignals(True)
        self.tabla.setRowCount(len(self.escenas))
        for f, e in enumerate(self.escenas):
            sentido = {"ASCENDING": "asc.", "DESCENDING": "desc."}.get(e["sentido"], "")
            textos = (e["fecha"], MODOS.get(e["modo"], e["pol"]), f"{e['orbita']} {sentido}",
                      f"{100 * e['cubre']:.0f} %", f"{e['bytes'] / 1e6:.0f} MB")
            for c, x in enumerate(textos):
                it = QTableWidgetItem(x)
                it.setToolTip(e["nombre"])
                if c == 0:
                    it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setCheckState(Qt.CheckState.Checked if e["nombre"] in t.sugeridas else Qt.CheckState.Unchecked)
                self.tabla.setItem(f, c, it)
        self.tabla.blockSignals(False)
        self.estado.setText(f"<b>{len(self.escenas)} escenas</b> tocan {self.texto_area}. Ya están marcadas las que hacen "
                            "falta para cubrirla; puede cambiar la fecha.")
        self._resumen()
        primera = next((i for i, e in enumerate(self.escenas) if e["nombre"] in t.sugeridas), 0)
        self.tabla.setCurrentCell(primera, 0)
        self.tabla.scrollToItem(self.tabla.item(primera, 0))

    def marcadas(self):
        return [e for f, e in enumerate(self.escenas) if self.tabla.item(f, 0) is not None
                and self.tabla.item(f, 0).checkState() == Qt.CheckState.Checked]

    def pedidos(self):
        return [q for q, c in (("DEM", self.c_dem), ("HH", self.c_hh), ("HV", self.c_hv)) if c.isChecked()]

    def _resumen(self, *_):
        m = self.marcadas()
        libre = self.t_bajar is None
        self.b_bajar.setEnabled(bool(libre and m and self.pedidos()))
        self.b_navegador.setEnabled(bool(self.escenas))
        self.b_zip.setEnabled(bool(libre and self.area is not None and self.pedidos()))
        self.b_cuenta.setEnabled(libre)
        if not m:
            self.resumen.setText("Marque al menos una escena." if self.escenas else "")
            return
        texto = (f"{len(m)} escena{'s' if len(m) > 1 else ''}: hasta {sum(e['bytes'] for e in m) / 1e6:.0f} MB. Cubren el "
                 f"{100 * alos.cobertura(m, self.area):.0f} % del área.")
        if self.c_hv.isChecked() and any(e["pol"] == "HH" for e in m):
            texto += " Las que dicen solo HH no traen HV."
        self.resumen.setText(texto)

    # ------------------------------------------------------------- miniatura y borde
    def _mostrar_escena(self, f):
        if not 0 <= f < len(self.escenas):
            return
        e = self.escenas[f]
        g = QgsGeometry(e["huella"])
        g.transform(QgsCoordinateTransform(SRC, self.canvas.mapSettings().destinationCrs(), QgsProject.instance()))
        self.huella.setToGeometry(g, None)
        self._soltar_vista()
        if not e["vista"]:
            self.vista.setText("Esta escena no tiene imagen de muestra.")
            return
        self.vista.setText("Trayendo la imagen…")
        self.resp_vista = QgsNetworkAccessManager.instance().get(QNetworkRequest(QUrl(e["vista"])))
        self.resp_vista.finished.connect(self._llego_vista)

    def _llego_vista(self):
        r, self.resp_vista = self.resp_vista, None
        if r is None:
            return
        pix = QPixmap()
        if r.error() == QNetworkReply.NetworkError.NoError and pix.loadFromData(bytes(r.readAll())):
            self.vista.setPixmap(pix.scaled(self.vista.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
        else:
            self.vista.setText("No se pudo traer la imagen.")
        r.deleteLater()

    def _soltar_vista(self):
        r, self.resp_vista = self.resp_vista, None
        if r is not None:
            r.finished.disconnect(self._llego_vista)
            r.abort()
            r.deleteLater()

    def _navegador(self):
        f = self.tabla.currentRow()
        if 0 <= f < len(self.escenas):
            QDesktopServices.openUrl(QUrl(self.escenas[f]["url"]))

    # ------------------------------------------------------------- cuenta
    def _pedir_cuenta(self):
        d = DialogoCuenta(self)
        if d.exec() != QDialog.DialogCode.Accepted:
            return False
        self.cuenta = d.datos()
        if d.recordar.isChecked():
            if not guardar_cuenta(*self.cuenta):
                QMessageBox.information(self, TITULO, "La cuenta no quedó guardada. Sirve mientras "
                                                      "QGIS esté abierto.")
        else:
            olvidar_cuenta()                                  # la guardada antes ya no manda
        return True

    # ------------------------------------------------------------- bajar
    def _salida(self):
        """(ruta sin extensión, sistema de coordenadas, si es temporal)."""
        temp = self.r_temporal.isChecked()
        if temp:
            base = os.path.join(temporal.nueva_descarga(), "ALOS PALSAR (temporal)")
        else:
            ruta = self.destino.filePath().strip()
            if not ruta:
                raise RuntimeError("Escoja la carpeta y el nombre en «Guardar en», o marque «Capa temporal».")
            base = os.path.abspath(ruta)
            if base.lower().endswith((".tif", ".tiff", ".gpkg")):
                base = os.path.splitext(base)[0]
            if not os.path.isdir(os.path.dirname(base)):
                raise RuntimeError(f"No existe la carpeta {os.path.dirname(base)}")
        crs = QgsProject.instance().crs()
        if not crs.isValid() or crs.isGeographic():
            crs = QgsCoordinateReferenceSystem("EPSG:9377")
        return base, crs, temp

    def _pedido(self, escenas):
        """Lo que distingue una descarga de otra: mismas escenas, capas, área, sistema y alturas = mismo resultado."""
        crs = QgsProject.instance().crs()
        return (tuple(sorted(e["nombre"] for e in escenas)), tuple(self.pedidos()), self.area.asWkt(6),
                crs.authid() or crs.toWkt(), self.c_mar.isChecked())

    def _repetida(self):
        """Si eso mismo ya se bajó como temporal, lo vuelve a mostrar arriba en vez de hacer otra copia igual."""
        previa = self.previas.get(self._pedido(self.marcadas())) if self.r_temporal.isChecked() else None
        if previa is None or not all(os.path.exists(s[2]) for s in previa.salidas):
            return False
        self.usadas, self.temporal = self.marcadas(), True
        self.b_carpeta.setVisible(False)
        n = self._cargar(previa)
        if not n:
            return False
        self.estado.setText(f"<b>Ya estaba bajada:</b> la puse arriba en la lista de capas, en el grupo "
                            f"«{self.nombre_grupo}».<br>Es temporal: se borra al cerrar QGIS.")
        return True

    def _bajar(self):
        if self._repetida():
            return
        if self.cuenta is None:
            self.cuenta = cuenta_guardada()
        if self.cuenta is None and not self._pedir_cuenta():
            return
        self._lanzar(self.marcadas(), self.cuenta, ())

    def _usar_zip(self):
        rutas, _ = QFileDialog.getOpenFileNames(self, "Escenas ALOS PALSAR ya bajadas", os.path.expanduser("~"),
                                                "Escenas ALOS PALSAR (AP_*.zip)")
        if rutas:
            self._lanzar([], None, rutas)

    def _lanzar(self, escenas, cuenta, zips):
        try:
            base, crs, temp = self._salida()
        except RuntimeError as e:
            QMessageBox.warning(self, TITULO, str(e))
            return
        # soltar lo que se va a reescribir (en Windows un archivo abierto no se puede reemplazar)
        inicio = os.path.normcase(base) + "_alos_"
        abiertas = [i for i, c in QgsProject.instance().mapLayers().items()
                    if os.path.normcase(os.path.abspath(c.source().split("|")[0])).startswith(inicio)]
        ya = sorted(os.path.basename(x) for x in glob.glob(glob.escape(base) + "_alos_*.tif"))
        if abiertas or ya:
            r = QMessageBox.question(self, TITULO, "Ya hay archivos ALOS PALSAR con ese nombre:\n\n• " + "\n• ".join(ya)
                                     + "\n\n¿Los reemplazo? Con «No» puede escoger otro nombre.",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return
            QgsProject.instance().removeMapLayers(abiertas)
        self.usadas, self.temporal = escenas, temp
        self.pedido = self._pedido(escenas) if temp and not zips else None
        self.b_carpeta.setVisible(False)
        self.t_bajar = alos.TareaAlos(escenas, self.pedidos(), self.area, base, crs, cuenta, self.c_mar.isChecked(),
                                      self._terminado, zips)
        self.t_bajar.progressChanged.connect(lambda p: self.progreso.setValue(int(p)))
        self.progreso.setValue(0)
        self.progreso.setVisible(True)
        self.estado.setText("Descargando… Puede seguir trabajando en QGIS; esta ventana avisa al terminar.")
        self.b_cerrar.setText("Cancelar")
        self._resumen()
        QgsApplication.taskManager().addTask(self.t_bajar)

    def _terminado(self, ok, t):
        cancelada = t.isCanceled()
        self.t_bajar = None
        self.progreso.setVisible(False)
        self.b_cerrar.setText("Cerrar")
        self._resumen()
        if any("clave" in e for e in t.errores):
            self.cuenta = None                                # la mala no se reusa: se vuelve a pedir
            olvidar_cuenta()
        n = self._cargar(t) if t.salidas else 0
        if n and not cancelada and not t.errores and self.pedido is not None:
            self.previas[self.pedido] = SimpleNamespace(salidas=list(t.salidas), base=t.base, errores=[])
        if cancelada:
            self.estado.setText("Descarga cancelada.")
        elif n:
            texto = f"<b>Listo:</b> {n} capa{'s' if n > 1 else ''} en el mapa, arriba en la lista de capas, en el grupo «{self.nombre_grupo}».<br>"
            if self.temporal:
                texto += ("Son temporales: se borran al cerrar QGIS. Si las quita del mapa, pulse «Descargar» y vuelven "
                          "sin bajarlas otra vez.")
            else:
                self.carpeta = os.path.dirname(t.base)
                texto += "Guardado en: " + ", ".join(html.escape(os.path.normpath(s[2])) for s in t.salidas)
                self.b_carpeta.setVisible(True)
            self.estado.setText(texto)
        else:
            self.estado.setText("<span style='color:#a33'>No quedó ninguna capa.</span>")
        if t.errores:
            from . import apoyo
            apoyo.anotar(t.errores)
            QMessageBox.warning(self, TITULO, "No se pudo completar todo:\n\n• " + "\n• ".join(t.errores))

    def _abrir_carpeta(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.carpeta))

    @staticmethod
    def _grupo(t):
        return "Insumos: " + os.path.basename(t.base)

    def _cargar(self, t):
        """Pone las capas en un grupo nuevo, arriba de todo y encendido. Reusar el grupo viejo las dejaba al final de él,
        a veces apagadas o debajo de otro mapa, y parecía que no había bajado nada (26 dic 2026)."""
        proy = QgsProject.instance()
        raiz = proy.layerTreeRoot()
        en_mapa = {os.path.normcase(os.path.abspath(c.source().split("|")[0])): c for c in proy.mapLayers().values()}
        for g in raiz.findGroups(True):                       # los que quedaron sin capas al quitarlas o reemplazarlas
            if not g.children() and re.fullmatch(re.escape(self._grupo(t)) + r"( \d+)?", g.name()):
                g.parent().removeChildNode(g)
        nombre, k = self._grupo(t), 1
        while raiz.findGroup(nombre + (f" {k}" if k > 1 else "")) is not None:
            k += 1
        self.nombre_grupo = nombre + (f" {k}" if k > 1 else "")
        grupo = raiz.insertGroup(0, self.nombre_grupo)
        n, ultima = 0, None
        for clave, titulo, ruta, nota in t.salidas:
            ya = en_mapa.get(os.path.normcase(os.path.abspath(ruta)))
            nodo = raiz.findLayer(ya.id()) if ya is not None else None
            if nodo is not None:                              # sigue en el mapa: se sube tal cual, con su estilo
                padre, copia = nodo.parent(), nodo.clone()
                grupo.addChildNode(copia)
                copia.setItemVisibilityChecked(True)
                padre.removeChildNode(nodo)
                if padre is not raiz and not padre.children() and padre.parent() is not None:
                    padre.parent().removeChildNode(padre)
                n, ultima = n + 1, ultima or ya
                continue
            if self.temporal:
                titulo += " (temporal)"
            r = QgsRasterLayer(ruta.replace("\\", "/"), titulo)
            if not r.isValid():
                t.errores.append(f"{titulo}: el archivo quedó en {ruta}, pero QGIS no lo abrió")
                continue
            m = QgsLayerMetadata()
            m.setTitle(titulo)
            m.setAbstract(alos.resumen_metadatos(titulo, nota, self.usadas, self.texto_area))
            m.setRights(["© JAXA/METI. Revise las condiciones de uso de la ASF y de JAXA."])
            r.setMetadata(m)
            r.setCustomProperty(PROP_CLAVE, clave)
            if clave.startswith("dem:"):
                r.setCustomProperty(PROP_DEM, "alos")         # «Consultar con clic» también lee esta altura
            # el radar tiene unos pocos brillos enormes: sin recortar extremos se ve negro
            r.setContrastEnhancement(QgsContrastEnhancement.ContrastEnhancementAlgorithm.StretchToMinimumMaximum,
                                     QgsRasterMinMaxOrigin.Limits.CumulativeCut)
            proy.addMapLayer(r, False)
            grupo.addLayer(r)
            n, ultima = n + 1, ultima or r
        if ultima is None:
            raiz.removeChildNode(grupo)
            return 0
        self.iface.setActiveLayer(ultima)                     # queda resaltada en la lista de capas
        caja = QgsCoordinateTransform(ultima.crs(), self.canvas.mapSettings().destinationCrs(),
                                      proy).transformBoundingBox(ultima.extent())
        if not self.canvas.extent().intersects(caja):         # solo si el mapa está mirando a otra parte
            self.canvas.setExtent(caja)
            self.canvas.refresh()
        return n

    # ------------------------------------------------------------- cierre
    def _cerrar_o_cancelar(self):
        if self.t_bajar is not None:
            self.t_bajar.cancel()
            self.estado.setText("Cancelando…")
        else:
            self.close()

    def showEvent(self, ev):
        self.huella.show()
        super().showEvent(ev)

    def hideEvent(self, ev):
        self.huella.hide()
        super().hideEvent(ev)

    def soltar(self):
        """Al cerrar el plugin: nada puede quedar llamando a esta ventana."""
        self._soltar_vista()
        for t in (self.t_buscar, self.t_bajar):
            if t is not None:
                t.al_terminar = lambda *_: None
                t.cancel()
        self.t_buscar = self.t_bajar = None
        self.canvas.scene().removeItem(self.huella)
        self.close()
        self.deleteLater()
