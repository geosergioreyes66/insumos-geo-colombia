"""Ventana única del aplicativo (panel acoplable)."""
import datetime
import html
import os
import tempfile

from qgis.core import (Qgis, QgsApplication, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem,
                       QgsCoordinateTransform, QgsDistanceArea, QgsRendererCategory,
                       QgsEditorWidgetSetup, QgsFillSymbol, QgsGeometry, QgsLayerTreeGroup, QgsLineSymbol,
                       QgsMapLayerProxyModel, QgsMarkerSymbol, QgsPalLayerSettings, QgsProject, QgsProperty,
                       QgsProviderRegistry, QgsRasterLayer, QgsSingleSymbolRenderer, QgsSymbolLayer, QgsTask,
                       QgsTextBufferSettings, QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.gui import QgsCollapsibleGroupBox, QgsDockWidget, QgsFileWidget, QgsMapLayerComboBox
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMenu,
                                 QMessageBox,
                                 QProgressBar, QPushButton, QRadioButton, QScrollArea, QTextBrowser, QTreeWidget,
                                 QTreeWidgetItem, QVBoxLayout, QWidget)

from . import carta_colores, catalogo, codigos, simbolos
from .descarga import TareaDescarga, metadatos
from .herramientas import HerramientaConsulta, HerramientaDibujo, HerramientaForma, es_poligono
from .servicios import (SRC, ErrorServicio, colores_oficiales, configurar_capa, lineas_oficiales, consultar_punto, copiar_estilo,
                        html_objeto)

TITULO = "Insumos geo Colombia"
FILTRO_VECTOR = ("Archivos vectoriales (*.shp *.gpkg *.geojson *.json *.kml *.kmz *.gml *.dxf *.gpx *.tab *.mif "
                 "*.fgb *.sqlite);;Todos los archivos (*.*)")
PROP_DEM = "insumos_geo/dem"
PROP_CLAVE = "insumos_geo/clave"
EN_EL_MAPA = "En el mapa del SGC"      # campo de los puntos de la geodatabase: «No» = el SGC no lo dibujó
VISTA = "Insumos geo: vista del área"


def _seccion(titulo, cerrada=False):
    """Sección del panel con flecha para abrirla o cerrarla (QGIS recuerda cómo la dejó el usuario)."""
    g = QgsCollapsibleGroupBox(titulo)
    g.setObjectName("insumos_geo_" + titulo.split(".")[0])
    g.setSaveCollapsedState(True)
    g.setCollapsed(cerrada)
    return g


def _ha(m2):
    return f"{m2 / 1e4:,.1f}".replace(",", " ").replace(".", ",").replace(" ", ".")


class TareaConsulta(QgsTask):
    """Consulta todas las capas marcadas en un punto, en segundo plano."""

    def __init__(self, capas, x, y, al_terminar):
        super().__init__("Insumos geo: consulta", QgsTask.Flag.CanCancel)
        self.capas, self.x, self.y, self.al_terminar = capas, x, y, al_terminar
        self.resultados = []                # (capa, [atributos] | mensaje de error)

    def run(self):
        for capa in self.capas:
            if self.isCanceled():
                return False
            try:
                self.resultados.append((capa, consultar_punto(capa, self.x, self.y)))
            except (ErrorServicio, RuntimeError) as e:
                self.resultados.append((capa, str(e)))
        return True

    def finished(self, ok):
        self.al_terminar(self)


class PanelInsumos(QgsDockWidget):
    def __init__(self, iface):
        super().__init__(TITULO)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.tareas = []
        self.geom_dibujo, self.crs_dibujo, self.capa_archivo = None, None, None
        self.herr_dibujo = self.herr_consulta = self.herr_anterior = None
        self.v_alos = None                       # ventana de ALOS PALSAR, se crea al pulsar su botón
        self.setObjectName("InsumosGeoColombia")
        cuerpo = QWidget()
        caja = QVBoxLayout(cuerpo)
        caja.setContentsMargins(6, 6, 6, 6)

        # ---------------- aviso de versión nueva (escondido hasta que GitHub diga que la hay)
        from . import actualizacion, apoyo
        self.franja_version = actualizacion.FranjaActualizacion(apoyo._version())
        caja.addWidget(self.franja_version)

        # ---------------- 1. Área de trabajo
        g1 = _seccion("1. Área de trabajo")
        v = QVBoxLayout(g1)
        self.a_pantalla = QRadioButton("Lo que se ve en la pantalla")
        self.a_archivo = QRadioButton("Una capa del proyecto o un archivo (shp, gpkg, kml…)")
        self.a_dibujo = QRadioButton("Dibujarla en el mapa (a mano alzada, rectángulo o círculo)")
        grupo = QButtonGroup(self)
        for b in (self.a_pantalla, self.a_archivo, self.a_dibujo):
            grupo.addButton(b)
        self.a_pantalla.setChecked(True)
        v.addWidget(self.a_pantalla)
        v.addWidget(self.a_archivo)
        self.combo = QgsMapLayerComboBox()
        filtro = getattr(getattr(Qgis, "LayerFilter", None), "PolygonLayer", None)
        self.combo.setFilters(filtro if filtro is not None else QgsMapLayerProxyModel.PolygonLayer)
        self.combo.setAllowEmptyLayer(True)
        self.combo.setLayer(None)
        self.combo.layerChanged.connect(self._capa_elegida)
        self.archivo = QgsFileWidget()
        self.archivo.setFilter(FILTRO_VECTOR)
        self.archivo.setDialogTitle("Archivo con el área de trabajo")
        self.archivo.fileChanged.connect(self._archivo_elegido)
        self.solo_sel = QCheckBox("Solo las entidades seleccionadas")
        sub = QVBoxLayout()
        sub.setContentsMargins(18, 0, 0, 0)
        sub.addWidget(self.combo)
        sub.addWidget(self.archivo)
        sub.addWidget(self.solo_sel)
        v.addLayout(sub)
        v.addWidget(self.a_dibujo)
        fila = QHBoxLayout()
        fila.setContentsMargins(18, 0, 0, 0)
        self.b_dibujar = QPushButton("Dibujar…")
        menu = QMenu(self.b_dibujar)
        for texto, forma in (("A mano alzada o con clics", "mano"), ("Rectángulo", "rectangulo"),
                             ("Círculo", "circulo")):
            menu.addAction(texto).triggered.connect(lambda _=False, f=forma: self._dibujar(f))
        self.b_dibujar.setMenu(menu)
        fila.addWidget(self.b_dibujar)
        fila.addStretch(1)
        v.addLayout(fila)
        self.info_area = QLabel()
        self.info_area.setWordWrap(True)
        v.addWidget(self.info_area)
        for b in (self.a_pantalla, self.a_archivo, self.a_dibujo):
            b.toggled.connect(self._actualizar_area)
        self.solo_sel.toggled.connect(self._actualizar_area)
        self.canvas.extentsChanged.connect(self._actualizar_si_pantalla)
        caja.addWidget(g1)

        # ---------------- 2. Capas
        g2 = _seccion("2. Capas")
        v = QVBoxLayout(g2)
        self.arbol = QTreeWidget()
        self.arbol.setHeaderHidden(True)
        self.arbol.setMinimumHeight(420)          # la barra de la derecha del panel deja bajar al resto
        self.arbol.setTextElideMode(Qt.TextElideMode.ElideNone)      # nombres completos, sin «…»
        self.arbol.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.arbol.header().setStretchLastSection(False)
        self.arbol.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.items = {}
        for grupo in catalogo.GRUPOS:
            raiz = QTreeWidgetItem(self.arbol, [grupo[0]])
            for c in grupo[1]:
                it = QTreeWidgetItem(raiz, [c["nombre"]])
                it.setCheckState(0, Qt.CheckState.Checked if c.get("marcada") else Qt.CheckState.Unchecked)
                it.setToolTip(0, f"{c['nombre']}\n{c['url']}")
                self.items[c["clave"]] = (it, c)
            raiz.setExpanded(grupo[2] if len(grupo) > 2 else True)
        raiz = QTreeWidgetItem(self.arbol, ["Modelos de elevación (DEM, se descargan recortados)"])
        for d in catalogo.DEMS:
            it = QTreeWidgetItem(raiz, [d["nombre"]])
            it.setCheckState(0, Qt.CheckState.Checked if d.get("marcada") else Qt.CheckState.Unchecked)
            self.items["dem:" + d["clave"]] = (it, d)
        raiz.setExpanded(True)
        v.addWidget(self.arbol)
        self.b_alos = QPushButton("ALOS PALSAR 12,5 m: radar y DEM…")
        self.b_alos.setToolTip("Busca las escenas del satélite ALOS (2006-2011) que tocan el área, para escoger la fecha y "
                               "bajarlas recortadas. Bajar pide una cuenta gratuita de NASA Earthdata.")
        self.b_alos.clicked.connect(self._alos)
        v.addWidget(self.b_alos)
        caja.addWidget(g2)

        # ---------------- 3. Acciones
        g3 = _seccion("3. Qué hacer")
        v = QVBoxLayout(g3)
        fila = QHBoxLayout()
        self.b_consultar = QPushButton("ⓘ Consultar con clic")
        self.b_consultar.setCheckable(True)
        self.b_consultar.setToolTip("Haga clic en el mapa: la información de todas las capas marcadas sale abajo.")
        self.b_consultar.toggled.connect(self._consultar_toggle)
        self.b_ver = QPushButton("Ver en el mapa (solo el área)")
        self.b_ver.setToolTip("Trae una sola vez lo que hay de las capas marcadas dentro del área y lo muestra, con su "
                              "estilo y nombres claros. Al hacer zoom ya no descarga nada más.")
        self.b_ver.clicked.connect(self._ver)
        fila.addWidget(self.b_consultar)
        fila.addWidget(self.b_ver)
        v.addLayout(fila)
        self.destino = QgsFileWidget()
        self.destino.setStorageMode(QgsFileWidget.StorageMode.SaveFile)
        self.destino.setFilter("GeoPackage (*.gpkg)")
        carpeta = QgsProject.instance().absolutePath() or os.path.join(os.path.expanduser("~"), "Documents")
        self.destino.setFilePath(os.path.join(carpeta, "Insumos_area.gpkg"))
        fila = QHBoxLayout()
        fila.addWidget(QLabel("Guardar en:"))
        fila.addWidget(self.destino, 1)
        v.addLayout(fila)
        self.b_descargar = QPushButton("⬇ Descargar recortado al área")
        self.b_descargar.setToolTip("Un GeoPackage con una tabla por capa (recortada, con estilo, hectáreas y metadatos) "
                                    "y un GeoTIFF por cada DEM marcado, recortado al área.")
        self.b_descargar.clicked.connect(self._descargar)
        v.addWidget(self.b_descargar)
        for b in (self.b_ver, self.b_descargar):       # para devolver la ayuda después de «Espere…»
            b.setProperty("ayuda", b.toolTip())
        self.progreso = QProgressBar()
        self.progreso.setVisible(False)
        v.addWidget(self.progreso)
        self.paso = QLabel()                           # qué está haciendo la descarga en este momento
        self.paso.setWordWrap(True)
        self.paso.setVisible(False)
        v.addWidget(self.paso)
        caja.addWidget(g3)

        # ---------------- 4. Información
        g4 = self.g4 = _seccion("4. Información del punto consultado")
        v = QVBoxLayout(g4)
        self.info = QTextBrowser()
        self.info.setOpenExternalLinks(True)
        self.info.setMinimumHeight(90)
        self.info.setMaximumHeight(170)            # chico: con la flecha de la sección se cierra del todo
        self.info.setHtml("<i>Active «Consultar con clic» y haga clic en el mapa.</i>")
        v.addWidget(self.info)
        caja.addWidget(g4)

        # ---------------- 5. Ajuste con puntos de control (planchas u otras imágenes)
        from .ajuste_puntos import SeccionAjuste
        self.ajuste = SeccionAjuste(iface, PROP_CLAVE)
        caja.addWidget(self.ajuste)
        caja.addStretch(1)                         # las secciones arriba; el espacio sobrante queda abajo
        from . import apoyo                        # donación y tarjeta de ORIGENIX, siempre al final
        caja.addWidget(apoyo.seccion())
        caja.addWidget(apoyo.reporte())            # «¿Le dio un error?»: abre el reporte en GitHub
        # todo el panel dentro de un área con barra de desplazamiento: así se lee completo aunque la ventana sea baja
        rollo = QScrollArea()
        rollo.setWidgetResizable(True)
        rollo.setFrameShape(QFrame.Shape.NoFrame)
        rollo.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        rollo.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)   # se ajusta al ancho
        rollo.setWidget(cuerpo)
        self.setWidget(rollo)
        self._actualizar_area()
        self.franja_version.revisar()              # pregunta a GitHub sin bloquear (una vez al día)

    # ============================================================== área
    def _capa_elegida(self, capa):
        if capa is not None:
            self.capa_archivo = None
            self.archivo.setFilePath("")
            self.a_archivo.setChecked(True)
        self._actualizar_area()

    def _archivo_elegido(self, ruta):
        self.capa_archivo = None
        if ruta:
            capa = QgsVectorLayer(ruta, os.path.splitext(os.path.basename(ruta))[0], "ogr")
            if not capa.isValid():
                QMessageBox.warning(self, TITULO, f"No se pudo abrir {ruta} como capa vectorial.")
                return
            self.capa_archivo = capa
            self.a_archivo.setChecked(True)
        self._actualizar_area()

    def _dibujar(self, forma="mano"):
        self.b_consultar.setChecked(False)
        herr = self.canvas.mapTool()
        if not isinstance(herr, (HerramientaDibujo, HerramientaForma)):   # al cambiar de forma, volver a la de antes
            self.herr_anterior = herr
        if forma == "mano":
            self.herr_dibujo = HerramientaDibujo(self.canvas, self._dibujo_terminado)
            aviso = ("Arrastre con el botón izquierdo (mano alzada) o haga clics. Clic derecho o doble clic: terminar · "
                     "Retroceso: borrar el último punto · Esc: cancelar.")
        else:
            self.herr_dibujo = HerramientaForma(self.canvas, self._dibujo_terminado, forma)
            aviso = ("Arrastre de una esquina a la otra (o clic, mover y clic). Esc o clic derecho: cancelar."
                     if forma == "rectangulo" else
                     "Arrastre desde el centro hacia afuera (o clic en el centro, mover y clic). "
                     "Esc o clic derecho: cancelar.")
        self.canvas.setMapTool(self.herr_dibujo)
        self.iface.messageBar().pushMessage(TITULO, aviso, Qgis.MessageLevel.Info, 15)

    def _dibujo_terminado(self, geometria):
        if self.herr_anterior is not None:
            self.canvas.setMapTool(self.herr_anterior)
        else:
            self.canvas.unsetMapTool(self.herr_dibujo)
        self.iface.messageBar().clearWidgets()
        if geometria is not None:
            self.geom_dibujo, self.crs_dibujo = geometria, self.canvas.mapSettings().destinationCrs()
            self.a_dibujo.setChecked(True)
        self._actualizar_area()

    def _actualizar_si_pantalla(self):
        if self.a_pantalla.isChecked():
            self._actualizar_area()

    def area(self):
        """(geometría en EPSG:4686, texto) del área elegida; lanza RuntimeError si falta algo."""
        proy = QgsProject.instance()
        if self.a_pantalla.isChecked():
            g = QgsGeometry.fromRect(self.canvas.extent())
            g.transform(QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(), SRC, proy))
            return g, "lo que se veía en la pantalla"
        if self.a_dibujo.isChecked():
            if self.geom_dibujo is None:
                raise RuntimeError("todavía no ha dibujado el área: use «Dibujar…»")
            g = QgsGeometry(self.geom_dibujo)
            g.transform(QgsCoordinateTransform(self.crs_dibujo, SRC, proy))
            return g.makeValid(), "un área dibujada en el mapa"
        capa = self.capa_archivo or self.combo.currentLayer()
        if capa is None:
            raise RuntimeError("elija una capa del proyecto o un archivo")
        sel = self.solo_sel.isChecked()
        if sel and capa.selectedFeatureCount() == 0:
            raise RuntimeError(f"«{capa.name()}» no tiene entidades seleccionadas")
        geoms = [f.geometry() for f in (capa.getSelectedFeatures() if sel else capa.getFeatures())
                 if f.hasGeometry() and not f.geometry().isEmpty()]
        if not geoms:
            raise RuntimeError(f"«{capa.name()}» no tiene geometrías")
        g = QgsGeometry.unaryUnion(geoms)
        if not es_poligono(g):
            raise RuntimeError(f"«{capa.name()}» no es de polígonos: hágale primero un buffer")
        g.transform(QgsCoordinateTransform(capa.crs(), SRC, proy))
        return g.makeValid(), f"el área de «{capa.name()}»" + (" (seleccionadas)" if sel else "")

    def _actualizar_area(self, *_):
        try:
            g, texto = self.area()
            da = QgsDistanceArea()
            da.setSourceCrs(SRC, QgsProject.instance().transformContext())
            da.setEllipsoid("GRS80")
            self.info_area.setText(f"Área: <b>{_ha(da.measureArea(g))} ha</b> · {html.escape(texto)}")
        except RuntimeError as e:
            self.info_area.setText(f"<span style='color:#a33'>{html.escape(str(e))}</span>")

    # ============================================================== capas marcadas
    def marcadas(self):
        vec = [c for k, (it, c) in self.items.items() if not k.startswith("dem:") and it.checkState(0) == Qt.CheckState.Checked]
        dems = [c for k, (it, c) in self.items.items() if k.startswith("dem:") and it.checkState(0) == Qt.CheckState.Checked]
        return vec, dems

    def preparar(self, claves):
        """Deja marcadas solo esas capas vectoriales (lo usa el menú de Fuentes libres); los DEM no se tocan."""
        for k, (it, c) in self.items.items():
            if not k.startswith("dem:"):
                it.setCheckState(0, Qt.CheckState.Checked if k in claves else Qt.CheckState.Unchecked)
        self._actualizar_area()
        self.raise_()

    def _grupo(self, nombre):
        raiz = QgsProject.instance().layerTreeRoot()
        g = raiz.findGroup(nombre)
        return g if isinstance(g, QgsLayerTreeGroup) else raiz.insertGroup(0, nombre)

    # ============================================================== consulta con clic
    def _consultar_toggle(self, activo):
        if activo:
            self.herr_anterior = self.canvas.mapTool()
            self.herr_consulta = HerramientaConsulta(self.canvas, self._clic, lambda: self.b_consultar.setChecked(False))
            self.canvas.setMapTool(self.herr_consulta)
        elif self.herr_consulta is not None and self.canvas.mapTool() is self.herr_consulta:
            self.canvas.unsetMapTool(self.herr_consulta)
            if self.herr_anterior is not None:
                self.canvas.setMapTool(self.herr_anterior)

    def _clic(self, punto):
        vec, _ = self.marcadas()
        crs = self.canvas.mapSettings().destinationCrs()
        p = QgsCoordinateTransform(crs, SRC, QgsProject.instance()).transform(punto)
        def num(v, dec):
            return f"{v:,.{dec}f}".replace(",", " ").replace(".", ",").replace(" ", ".")
        nombre_src = crs.authid() or crs.description() or "SRC del mapa"
        cab = (f"<div style='color:#555'>Punto: lat {num(p.y(), 5)}, lon {num(p.x(), 5)} (MAGNA-SIRGAS)"
               f" · {num(punto.x(), 1)} E, {num(punto.y(), 1)} N ({html.escape(nombre_src)})</div>")
        alturas = self._alturas(punto, crs)
        if self.g4.isCollapsed():                      # si la cerró, se abre para mostrar la respuesta
            self.g4.setCollapsed(False)
        self.info.setHtml(cab + alturas + "<p><i>Consultando…</i></p>")
        if not vec:
            self.info.setHtml(cab + alturas + "<p><i>No hay capas marcadas en «2. Capas».</i></p>")
            return
        t = TareaConsulta(vec, p.x(), p.y(), lambda tarea: self._mostrar(tarea, cab + alturas))
        self.tareas.append(t)
        QgsApplication.taskManager().addTask(t)

    def _alturas(self, punto, crs):
        """Altura en el punto según los DEM descargados con el aplicativo que estén cargados."""
        filas = []
        for capa in QgsProject.instance().mapLayers().values():
            if isinstance(capa, QgsRasterLayer) and capa.customProperty(PROP_DEM):
                p = QgsCoordinateTransform(crs, capa.crs(), QgsProject.instance()).transform(punto)
                v, ok = capa.dataProvider().sample(p, 1)
                if ok:
                    filas.append(f"{html.escape(capa.name())}: <b>{v:,.1f} m</b>".replace(",", "X").replace(".", ",").replace("X", "."))
        return ("<div style='margin-top:4px'>Altura: " + " · ".join(filas) + "</div>") if filas else ""

    def _mostrar(self, tarea, cabecera):
        if tarea in self.tareas:
            self.tareas.remove(tarea)
        partes = [cabecera]
        for capa, res in tarea.resultados:
            partes.append(f"<h4 style='margin:10px 0 2px 0;color:#0B3D91'>{html.escape(capa['nombre'])}</h4>")
            if res is None:
                partes.append("<i style='color:#777'>Este mapa el SGC lo publica solo como imagen de colores: no trae "
                              "valores para consultar. Mírelo en el mapa con su leyenda.</i>")
            elif isinstance(res, str):
                partes.append(f"<i style='color:#a33'>No respondió: {html.escape(res)}</i>")
            elif not res:
                partes.append("<i style='color:#777'>Sin datos en este punto.</i>")
            else:
                for atr in res:
                    partes.append(html_objeto(capa, atr) + "<hr style='border:0;border-top:1px solid #ddd'>")
        self.info.setHtml("".join(partes))

    # ============================================================== ver en vivo
    def _ver(self):
        """Trae UNA sola vez lo que hay dentro del área y lo muestra. Antes cargaba el servicio en vivo y QGIS
        volvía a descargar en cada zoom o desplazamiento; ahora las capas quedan fijas (en un GeoPackage temporal)."""
        vec, dems = self.marcadas()
        if not vec:
            QMessageBox.information(self, TITULO, "Marque al menos una capa (los DEM se obtienen con «Descargar»).")
            return
        try:
            g, texto = self.area()
        except RuntimeError as e:
            QMessageBox.warning(self, TITULO, str(e))
            return
        carpeta = os.path.join(tempfile.gettempdir(), "insumos_geo_vista")
        os.makedirs(carpeta, exist_ok=True)
        ruta = os.path.join(carpeta, f"vista_{datetime.datetime.now():%Y%m%d_%H%M%S}.gpkg")
        crs = QgsProject.instance().crs()
        if not crs.isValid() or crs.isGeographic():
            crs = QgsCoordinateReferenceSystem("EPSG:9377")
        # planchas con PDF: también el mapa (sin la memoria), en la carpeta temporal de la vista; los PDF quedan
        # además en una caché para no bajarlos otra vez en la vista siguiente
        con_pdf = "mapa" if any(c.get("pdf") for c in vec) else False
        t = TareaDescarga(vec, [], g, texto, ruta, crs, con_pdf=con_pdf)
        t.cache_pdf = os.path.join(carpeta, "cache_planchas_pdf")
        t.al_terminar = self._vista_terminada
        t.progressChanged.connect(lambda p: self.progreso.setValue(int(p)))
        t.paso.connect(self.paso.setText)
        self.progreso.setValue(0)
        self.progreso.setVisible(True)
        self.paso.setText("Empezando…")
        self.paso.setVisible(True)
        self.tareas.append(t)
        self._bloquear()
        QgsApplication.taskManager().addTask(t)
        self.iface.messageBar().pushMessage(TITULO, f"Trayendo {len(vec)} capas de {texto} (una sola vez)…"
                                            + self._falta_estructural(vec), Qgis.MessageLevel.Info, 8)
        if con_pdf:
            self.iface.messageBar().pushMessage(
                TITULO, "Trayendo también el mapa geológico en PDF de cada plancha y poniéndolo en su sitio (de 6 a "
                        "20 MB por plancha; puede tardar). Queda en una carpeta temporal: para guardarlo con la memoria "
                        "use «Descargar recortado».", Qgis.MessageLevel.Info, 15)
        self._ventana_apoyo()

    def _ventana_apoyo(self):
        """Ventana de donación y ORIGENIX al pulsar «Ver» o «Descargar»; se cierra con «Aceptar». Sale una vez al día:
        en cada pulsación cansaba (Sergio, 26 dic 2026). Lo mismo está siempre al final del panel."""
        from . import apoyo
        if not apoyo.toca_hoy():
            return
        d = getattr(self, "_apoyo", None)
        try:
            if d is not None and d.isVisible():       # ya abierta (dos clics seguidos): solo traerla al frente
                d.raise_()
                return
        except RuntimeError:                          # cerrada y borrada por Qt
            pass
        self._apoyo = apoyo.ventana(self.iface.mainWindow())

    def _bloquear(self):
        """«Ver» y «Descargar» quedan apagados mientras corra cualquier vista o descarga: pulsarlos de nuevo
        lanzaba otra tarea igual encima (cuatro vistas en cuatro minutos)."""
        ocupado = any(isinstance(x, TareaDescarga) for x in self.tareas)
        aviso = "Espere: hay una descarga en curso (barra de progreso abajo)." if ocupado else ""
        for b in (self.b_ver, self.b_descargar):
            b.setEnabled(not ocupado)
            b.setToolTip(aviso or b.property("ayuda") or "")

    def _vista_terminada(self, ok, t):
        try:
            self._cargar_resultado(t, VISTA)
        finally:
            if t in self.tareas:
                self.tareas.remove(t)
            self._bloquear()

    def _activar_avisos(self):
        accion = getattr(self.iface, "actionMapTips", lambda: None)()
        if accion is not None and not accion.isChecked():
            accion.trigger()

    # ============================================================== ALOS PALSAR
    def _alos(self):
        """Ventana aparte: hay que escoger fecha entre varias escenas y la descarga pide cuenta de la NASA."""
        try:
            g, texto = self.area()
        except RuntimeError as e:
            QMessageBox.warning(self, TITULO, str(e))
            return
        if g.boundingBox().width() * g.boundingBox().height() > 2.0:      # grados²: unos 24.000 km² en Colombia
            QMessageBox.information(self, TITULO, "El área es muy grande para ALOS PALSAR: serían decenas de escenas de unos "
                                                  "300 MB cada una.\n\nAcérquese en el mapa, o elija una capa o dibuje un área "
                                                  "más pequeña (hasta unos 150 × 150 km).")
            return
        if self.v_alos is None:
            from .ventana_alos import VentanaAlos
            self.v_alos = VentanaAlos(self)
        self.v_alos.show()
        self.v_alos.raise_()
        self.v_alos.buscar(g, texto)

    # ============================================================== descargar
    def _descargar(self):
        vec, dems = self.marcadas()
        if not vec and not dems:
            QMessageBox.information(self, TITULO, "Marque al menos una capa o un DEM.")
            return
        try:
            g, texto = self.area()
        except RuntimeError as e:
            QMessageBox.warning(self, TITULO, str(e))
            return
        ruta = self.destino.filePath().strip()
        if not ruta:
            QMessageBox.warning(self, TITULO, "Elija dónde guardar el GeoPackage.")
            return
        if not ruta.lower().endswith(".gpkg"):
            ruta += ".gpkg"
        crs = QgsProject.instance().crs()
        if not crs.isValid() or crs.isGeographic():
            crs = QgsCoordinateReferenceSystem("EPSG:9377")
        # Si el GeoPackage ya existe y es de la misma área, se le AGREGAN las capas nuevas (bajar geología y después
        # fallas deja las dos). Si es de otra área, se pregunta antes de reemplazarlo.
        agregar = True
        if os.path.exists(ruta) and not self._misma_area_archivo(ruta, g):
            r = QMessageBox.question(
                self, TITULO,
                f"«{os.path.basename(ruta)}» ya tiene capas de OTRA área.\n\n"
                "Sí: reemplazar el archivo (se pierden las capas que tiene).\n"
                "No: cancelar, para poner otro nombre en «Guardar en» y conservarlo.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                return
            agregar = False
        # soltar del proyecto lo que se va a sobrescribir (en Windows un archivo abierto no se puede reemplazar)
        base = os.path.normcase(os.path.splitext(os.path.abspath(ruta))[0])
        gpkg = base + ".gpkg"
        if agregar:
            tablas = {"area_de_trabajo"} | {c["clave"] for c in vec if not catalogo.es_imagen(c)}
            tifs = {f"{base}_{d['clave']}.tif" for d in dems} | \
                   {f"{base}_{c['clave']}.tif" for c in vec if catalogo.es_imagen(c)}
        else:
            tablas = None
            tifs = {f"{base}_{d['clave']}.tif" for d in catalogo.DEMS} | \
                   {f"{base}_{c['clave']}.tif" for c in catalogo.todas() if catalogo.es_imagen(c)}

        carpeta_pdf = base + "_planchas_pdf"
        con_planchas = tablas is None or "planchas_100k" in tablas or "planchas_kmz" in tablas             or "planchas_estructural" in tablas

        def se_reescribe(c):
            partes = c.source().split("|")
            archivo = os.path.normcase(os.path.abspath(partes[0]))
            if con_planchas and archivo.startswith(carpeta_pdf + os.sep):
                return True                                   # mapas de plancha ya puestos en su sitio
            if archivo == gpkg:
                tabla = next((p.split("=", 1)[1] for p in partes[1:] if p.startswith("layername=")), "")
                # «planchas_kmz__fallas»: tablas del mapa editable (una por capa del KMZ)
                return tablas is None or tabla in tablas or tabla.split("__")[0] in tablas
            return archivo in tifs

        abiertas = [i for i, c in QgsProject.instance().mapLayers().items() if se_reescribe(c)]
        if abiertas:
            QgsProject.instance().removeMapLayers(abiertas)
        t = TareaDescarga(vec, dems, g, texto, ruta, crs, con_pdf=True, agregar=agregar)
        t.al_terminar = self._descarga_terminada
        t.progressChanged.connect(lambda p: self.progreso.setValue(int(p)))
        t.paso.connect(self.paso.setText)
        self.progreso.setValue(0)
        self.progreso.setVisible(True)
        self.paso.setText("Empezando…")
        self.paso.setVisible(True)
        self.tareas.append(t)
        self._bloquear()
        QgsApplication.taskManager().addTask(t)
        self.iface.messageBar().pushMessage(TITULO, f"Descargando {len(vec)} capas y {len(dems)} DEM de {texto}…"
                                            + self._falta_estructural(vec), Qgis.MessageLevel.Info, 8)
        self._ventana_apoyo()

    @staticmethod
    def _fallas_con_simbolo(q):
        """Fallas y pliegues de los servicios del SGC con los símbolos del plugin. El renderer que copia QGIS
        del servidor convierte las líneas con dientes de ArcGIS en una línea simple de 8 pt (barras negras)."""
        r = q.renderer()
        if q.geometryType() != Qgis.GeometryType.Line or not isinstance(r, QgsCategorizedSymbolRenderer):
            return
        nombre = q.name()
        for i, cat in enumerate(r.categories()):
            texto = cat.label() or str(cat.value() or "")
            if codigos.estilo_linea(texto, nombre)[0] not in ("falla", "pliegue", "lineamiento"):
                continue
            try:
                r.updateCategorySymbol(i, simbolos.linea(texto, nombre, cat.symbol().color().name()))
            except Exception:
                pass

    @staticmethod
    def _falta_estructural(vec):
        """Recordatorio cuando se pide la geología de las planchas sin su parte estructural (casilla aparte)."""
        claves = {c["clave"] for c in vec}
        if "planchas_kmz" in claves and "planchas_estructural" not in claves:
            return (" Las fallas, pliegues y datos estructurales de las planchas no vienen: están en la casilla "
                    "«Mapa editable de las planchas 1:100.000: estructural».")
        return ""

    @staticmethod
    def _misma_geometria(capa_area, g4686):
        """True si la capa de área (de una descarga o vista anterior) es la misma área que g (EPSG:4686)."""
        if capa_area is None or not capa_area.isValid():
            return False
        f = next(capa_area.getFeatures(), None)
        if f is None or not f.hasGeometry():
            return False
        a = f.geometry()
        b = QgsGeometry(g4686)
        b.transform(QgsCoordinateTransform(SRC, capa_area.crs(), QgsProject.instance()))
        mayor = max(a.area(), b.area())
        return mayor > 0 and a.symDifference(b).area() / mayor < 0.005     # menos de 0,5 % de diferencia

    def _misma_area_archivo(self, ruta, g4686):
        return self._misma_geometria(QgsVectorLayer(f"{ruta}|layername=area_de_trabajo", "area", "ogr"), g4686)

    @staticmethod
    def _solo_contorno(capa, expresion):
        """Índices (planchas): borde sin relleno y el rótulo en el centro, para no tapar el mapa."""
        capa.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {"color": "0,0,0,0", "outline_color": "20,60,140,255", "outline_width": "0.6", "outline_style": "dash"})))
        rotulo = QgsPalLayerSettings()
        rotulo.fieldName = expresion
        rotulo.isExpression = True
        formato = QgsTextFormat()
        formato.setSize(11)
        formato.setColor(QColor(20, 60, 140))
        fuente = formato.font()
        fuente.setBold(True)
        formato.setFont(fuente)
        borde = QgsTextBufferSettings()
        borde.setEnabled(True)
        borde.setSize(1)
        borde.setColor(QColor(255, 255, 255))
        formato.setBuffer(borde)
        rotulo.setFormat(formato)
        capa.setLabeling(QgsVectorLayerSimpleLabeling(rotulo))
        capa.setLabelsEnabled(True)

    @staticmethod
    def _clave_de(capa):
        """Qué capa del catálogo es (para reemplazar solo las repetidas al cargar)."""
        k = capa.customProperty(PROP_CLAVE)
        if k:
            return k
        if capa.customProperty(PROP_DEM):
            return "dem:" + capa.customProperty(PROP_DEM)
        s = capa.source()
        if "|layername=" in s:
            n = s.split("|layername=")[1].split("|")[0]
            return "area" if n == "area_de_trabajo" else n
        return None

    def _descarga_terminada(self, ok, t):
        try:
            self._cargar_resultado(t, "Insumos: " + os.path.splitext(os.path.basename(t.ruta))[0])
        finally:
            if t in self.tareas:
                self.tareas.remove(t)
            self._bloquear()

    def _cargar_resultado(self, t, nombre_grupo):
        """Agrega al proyecto, en un grupo, el área y las tablas del GeoPackage (capas fijas: al hacer zoom no
        se vuelve a consultar el servicio) y los DEM."""
        if t in self.tareas:
            self.tareas.remove(t)
        self.progreso.setVisible(False)
        self.paso.setVisible(False)
        proy = QgsProject.instance()
        grupo = self._grupo(nombre_grupo)
        # Vista: las capas se van sumando, como capas temporales de QGIS, aunque el área haya cambiado (con el área
        # «pantalla» basta mover el mapa para que cambie): solo se reemplazan las que se volvieron a traer.
        # Descarga: si el GeoPackage se reemplazó (otra área), las capas viejas apuntan a un archivo que ya no
        # existe y se quitan todas.
        viejas = [n.layer() for n in grupo.findLayers() if n.layer() is not None]
        conservar = nombre_grupo == VISTA or getattr(t, "agregar", False)
        nuevas = {"area"} | set(t.hechas) | set(t.imagenes) | {"dem:" + k for k in t.tifs} | \
                 {"plancha:" + n for n, _ in getattr(t, "planchas", [])}
        claves_kmz = {k[4] for k in getattr(t, "kmz", [])}          # se vuelve a traer el mapa editable entero
        quitar = [c.id() for c in viejas if not conservar or self._clave_de(c) in nuevas
                  or (self._clave_de(c) or "").split("__")[0] in claves_kmz]
        if quitar:
            proy.removeMapLayers(quitar)
        if os.path.exists(t.ruta):
            zona = QgsVectorLayer(f"{t.ruta}|layername=area_de_trabajo", "Área de trabajo", "ogr")
            if zona.isValid():
                zona.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
                    {"color": "0,0,0,0", "outline_color": "230,30,30,255", "outline_width": "0.7"})))
                zona.saveStyleToDatabase("borde", "Borde rojo del área de trabajo", True, "")
                zona.setCustomProperty(PROP_CLAVE, "area")
                proy.addMapLayer(zona, False)
                grupo.insertLayer(0, zona)                          # el borde siempre arriba
        imagenes = []                                            # van debajo de los vectores
        for clave, (tif, leyenda) in t.imagenes.items():
            capa = self.items[clave][1]
            r = QgsRasterLayer(tif, capa["nombre"])
            if not r.isValid():
                continue
            if leyenda and hasattr(r, "setLegendPlaceholderImage"):
                r.setLegendPlaceholderImage(leyenda)
            m = metadatos(capa, 1, t.texto_area)
            m.setAbstract(f"{capa['nombre']}: imagen del Servicio Geológico Colombiano recortada a {t.texto_area}. "
                          f"Los colores son los del SGC (ver la leyenda)"
                          + (". El valor de cada punto se consulta con «Consultar con clic» del aplicativo"
                             if capa.get("consultable") else "")
                          + f".\nFuente: {capa['url']}\nDescargado el {datetime.date.today().isoformat()}.")
            r.setMetadata(m)
            r.setCustomProperty(PROP_CLAVE, clave)
            imagenes.append(r)
        for clave, (n, valores) in t.hechas.items():
            capa = dict(self.items[clave][1])
            capa["url"] = t.urls.get(clave) or capa["url"]       # capas repartidas: la parte que trajo datos
            q = QgsVectorLayer(f"{t.ruta}|layername={clave}", capa["nombre"], "ogr")
            if not q.isValid():
                continue
            vivo = QgsVectorLayer(f"url='{capa['url']}'", "vivo", "arcgisfeatureserver")
            copiar_estilo(q, vivo.renderer() if vivo.isValid() else None, valores=valores)
            if capa.get("colores"):
                colores_oficiales(q, capa["colores"])     # el servicio no trae los colores del mapa impreso
            self._fallas_con_simbolo(q)
            if capa.get("lineas"):
                lineas_oficiales(q, *capa["lineas"])      # fallas y pliegues 2023: símbolos del mapa impreso
            if capa.get("contorno"):
                self._solo_contorno(q, capa["contorno"])
            try:
                configurar_capa(q, capa)
            except ErrorServicio:
                pass
            q.setMetadata(metadatos(capa, n, t.texto_area))
            q.saveStyleToDatabase("estilo", "Estilo del servicio y campos legibles", True, "")
            try:
                QgsProviderRegistry.instance().providerMetadata("ogr").saveLayerMetadata(q.source(), q.metadata())
            except Exception:
                pass
            q.setCustomProperty(PROP_CLAVE, clave)
            proy.addMapLayer(q, False)
            grupo.insertLayer(1, q)              # debajo del borde y encima de lo que ya había (imágenes, DEM)
        if getattr(t, "kmz", None) or getattr(t, "kmz_dibujo", None):
            self._cargar_kmz(t, grupo)
        for n, tif in getattr(t, "planchas", []):                # mapas en PDF de las planchas, en su sitio
            r = QgsRasterLayer(tif, f"Plancha {n}: mapa geológico 1:100.000 (PDF del SGC)")
            if not r.isValid():
                continue
            m = r.metadata()
            m.setTitle(r.name())
            if tif.endswith("_georref_sgc.tif"):
                m.setAbstract(f"Mapa geológico de la plancha {n} a escala 1:100.000: PDF que el Servicio Geológico "
                              f"Colombiano publica ya georreferenciado en Origen Nacional (EPSG 9377), recortado al "
                              f"borde del mapa. Es una imagen: esta plancha no tiene mapa editable (KMZ) publicado.\n"
                              f"PDF: {tif[:-4]}.pdf")
            else:
                m.setAbstract(f"Mapa geológico de la plancha {n} a escala 1:100.000, tomado del PDF del Servicio "
                              f"Geológico Colombiano y puesto en sus coordenadas (recuadro del mapa ajustado a las "
                              f"esquinas de la plancha). Es una imagen: para los datos de cada unidad vea la memoria "
                              f"en PDF.\nPDF: {tif[:-4]}.pdf")
            r.setMetadata(m)
            r.setCustomProperty(PROP_CLAVE, "plancha:" + n)
            proy.addMapLayer(r, False)
            grupo.addLayer(r)
        for r in imagenes:
            proy.addMapLayer(r, False)
            grupo.addLayer(r).setItemVisibilityChecked(r is imagenes[0])   # varias imágenes se taparían entre sí
        for clave, (tif, z, res) in t.tifs.items():
            d = self.items["dem:" + clave][1]
            r = QgsRasterLayer(tif, f"{d['nombre']} (≈{res:.0f} m)")
            if r.isValid():
                r.setCustomProperty(PROP_DEM, clave)
                proy.addMapLayer(r, False)
                grupo.addLayer(r)
        self._activar_avisos()
        if getattr(t, "planchas", None):
            self.ajuste._elegir_plancha()                  # lista para cuadrarla con puntos si hace falta
        n_capas = len(t.hechas) + len(t.imagenes) + len(getattr(t, "kmz", []))
        if nombre_grupo == VISTA:
            resumen = (f"{n_capas} capas del área en el grupo «{VISTA}». Son fijas: al hacer zoom ya no se "
                       "descarga nada más")
        else:
            resumen = f"{n_capas} capas y {len(t.tifs)} DEM guardados en {t.ruta}"
            if conservar and len(grupo.findLayers()) > n_capas + len(t.tifs) + 1:
                resumen += " (se agregaron; las capas que ya tenía el archivo se conservan)"
            if t.pdfs:
                resumen += f"; {len(t.pdfs)} PDF de planchas en {os.path.dirname(t.pdfs[0])}"
            if getattr(t, "planchas", None):
                resumen += (f"; el mapa de la plancha {', '.join(n for n, _ in t.planchas)} quedó en el mapa, "
                            "en su sitio")
        avisos = list(dict.fromkeys(getattr(t, "avisos", [])))
        en_cuenta = "\n\nTenga en cuenta:\n• " + "\n• ".join(avisos) if avisos else ""
        if t.errores:
            from . import apoyo
            apoyo.anotar(avisos + t.errores)           # para el botón «Reportar un error» del final del panel
            caja = QMessageBox(QMessageBox.Icon.Warning, TITULO,
                               resumen + ".\n\nNo se pudo:\n• " + "\n• ".join(t.errores) + en_cuenta, parent=self)
            reportar = caja.addButton("Reportar este error", QMessageBox.ButtonRole.ActionRole)
            caja.addButton(QMessageBox.StandardButton.Ok)
            caja.exec()
            if caja.clickedButton() is reportar:
                apoyo.abrir(apoyo.url_reporte())
        elif avisos:                                   # nada falló: sin triángulo ni botón de reportar
            QMessageBox(QMessageBox.Icon.Information, TITULO, resumen + "." + en_cuenta,
                        QMessageBox.StandardButton.Ok, self).exec()
        else:
            self.iface.messageBar().pushMessage(TITULO, resumen, Qgis.MessageLevel.Success, 10)

    def _cargar_kmz(self, t, grupo):
        """Capas del mapa editable de las planchas (KMZ del SGC), con los colores del SGC: un subgrupo por cada
        parte marcada en el catálogo (geología; estructural), cada uno con su dibujo oficial del SGC."""
        dibujos = getattr(t, "kmz_dibujo", [])
        claves = list(dict.fromkeys([k[4] for k in t.kmz] + [d[3] for d in dibujos]))
        for clave in claves:
            self._cargar_kmz_parte(t, grupo, clave, [k for k in t.kmz if k[4] == clave],
                                   [d[:3] for d in dibujos if d[3] == clave])

    def _cargar_kmz_parte(self, t, grupo, clave, entradas, dibujos):
        """Una parte del mapa editable (las tablas 'entradas' y las imágenes 'dibujos') en su subgrupo."""
        proy = QgsProject.instance()
        titulo = self.items[clave][1]["nombre"]
        sub = next((g for g in grupo.children() if isinstance(g, QgsLayerTreeGroup) and g.name() == titulo), None)
        if sub is None:
            sub = grupo.insertGroup(1, titulo)
        for tabla, nombre, tipo, n, _ in entradas:         # vienen polígonos, líneas, puntos: cada una arriba
            q = QgsVectorLayer(f"{t.ruta}|layername={tabla}", nombre, "ogr")
            if not q.isValid():
                continue
            campos = q.fields().names()
            if tipo == "poligono":
                s = QgsFillSymbol.createSimple({"color": "200,200,200,255", "outline_color": "90,90,90,255",
                                                "outline_width": "0.1"})
                s.symbolLayer(0).setDataDefinedProperty(QgsSymbolLayer.Property.FillColor,
                                                        QgsProperty.fromField("color_sgc"))
            elif tipo == "linea":
                ancho = "0.5" if "falla" in nombre.lower() else "0.3"
                s = QgsLineSymbol.createSimple({"line_color": "0,0,0,255", "line_width": ancho})
                s.symbolLayer(0).setDataDefinedProperty(QgsSymbolLayer.Property.StrokeColor,
                                                        QgsProperty.fromField("color_sgc"))
            elif simbolos.es_estructural(campos):   # datos estructurales: raya en la dirección del rumbo
                s = QgsMarkerSymbol.createSimple({"name": "line", "size": "4", "line_width": "0.4",
                                                  "color": "0,0,0,255", "outline_color": "0,0,0,255"})
                # el «Rumbo» del KMZ y el «Azimut» de la geodatabase son la dirección del buzamiento: rumbo a 90°
                s.setDataDefinedAngle(QgsProperty.fromExpression(simbolos.direccion(campos) + " - 90"))
            else:
                s = QgsMarkerSymbol.createSimple({"name": "circle", "size": "1.8", "color": "255,255,255,255",
                                                  "outline_color": "0,0,0,255"})
            if tipo != "poligono" and "Clase" in campos:
                try:
                    q.setRenderer(self._por_clase(q, s, tipo, nombre))
                except Exception:        # un símbolo que falle no debe dejar sin cargar el resto de capas
                    q.setRenderer(QgsSingleSymbolRenderer(s))
            elif tipo == "poligono" and "Símbolo" in campos:
                q.setRenderer(self._por_simbolo(q))
            else:
                q.setRenderer(QgsSingleSymbolRenderer(s))
            rotulo = simbolos.buzamiento(campos) if tipo == "punto" else None
            if rotulo is not None:                         # el buzamiento escrito junto a cada dato
                q.setLabeling(QgsVectorLayerSimpleLabeling(rotulo))
                q.setLabelsEnabled(True)
            elif tipo == "punto" and simbolos.etiqueta_mina(campos):
                self._etiqueta_minas(q)
            if tipo == "punto":
                # los símbolos están hechos para 1:100.000: más lejos que 1:250.000 los datos estructurales,
                # estaciones e íconos se amontonan en una mancha (y miles de íconos raster pesan mucho)
                q.setScaleBasedVisibility(True)
                q.setMinimumScale(250000)
            for i, c in enumerate(campos):
                if c in ("fid", "color_sgc", "icono_sgc", "giro_sgc"):
                    q.setEditorWidgetSetup(i, QgsEditorWidgetSetup("Hidden", {}))
            principal = next((c for c in ("Símbolo", "Símbolo UG", "Símbolo UGM", "Nombre de la falla", "Clase",
                                          "Código", "COD",
                                          "SIMBOLO") if c in campos), "Plancha")
            q.setDisplayExpression(f'"{principal}"')
            filas = "".join(f'<br><small>{html.escape(c)}: [% "{c}" %]</small>' for c in campos
                            if c not in ("fid", "color_sgc", "icono_sgc", "giro_sgc", principal))
            q.setMapTipTemplate(f'<b>{html.escape(nombre)}: [% "{principal}" %]</b>{filas}')
            m = q.metadata()
            m.setTitle(f"{nombre} (mapa editable de la plancha)")
            m.setAbstract(f"{nombre}: {n} objetos del mapa geológico 1:100.000 en vectores que publica el Servicio "
                          f"Geológico Colombiano (KMZ guardado junto al PDF de cada plancha), recortados a "
                          f"{t.texto_area}. Los rellenos de las unidades son los oficiales del SGC según el "
                          f"número de la carta de colores; si no lo traen, el color del KMZ o del mapa PDF (campo "
                          f"color_sgc). El campo Plancha dice de qué plancha viene cada objeto.\nKMZ: {os.path.splitext(t.ruta)[0]}_planchas_kmz\n"
                          f"Descargado el {datetime.date.today().isoformat()}.")
            q.setMetadata(m)
            q.saveStyleToDatabase("estilo", "Colores del SGC", True, "")
            q.setCustomProperty(PROP_CLAVE, tabla)
            proy.addMapLayer(q, False)
            nodo = sub.insertLayer(0, q)
            if nombre.lower().startswith("estaciones geol"):
                nodo.setItemVisibilityChecked(False)     # el mapa oficial no las dibuja: se prenden si se quieren
        # dibujo oficial del SGC (imagen del KMZ), apagado, para comparar con los símbolos armados en QGIS
        if dibujos:
            nombre_g = "Dibujo oficial del SGC (imagen del KMZ)"
            g = next((x for x in sub.children() if isinstance(x, QgsLayerTreeGroup) and x.name() == nombre_g), None)
            if g is None:
                g = sub.addGroup(nombre_g)
            g.setItemVisibilityChecked(False)
            for n, nombre, tif in dibujos:
                r = QgsRasterLayer(tif, f"{nombre} · plancha {n}")
                if not r.isValid():
                    continue
                m = r.metadata()
                m.setTitle(r.name())
                m.setAbstract(f"{nombre} de la plancha {n} tal como la dibuja el Servicio Geológico Colombiano "
                              f"(triángulos, flechas, rayas), sacado del KMZ que publica: es la imagen que ArcGIS "
                              f"exportó junto a los vectores, recortada a {t.texto_area}. Es una imagen (unos 10 m "
                              f"por píxel): sirve para comparar, no se edita.\n{tif}")
                r.setMetadata(m)
                r.setCustomProperty(PROP_CLAVE, f"{clave}__dibujo_{n}_{nombre}")
                proy.addMapLayer(r, False)
                g.addLayer(r)

    @staticmethod
    def _etiqueta_minas(q):
        """El mineral o material de cada mina (Ca, Ba…) escrito junto a su símbolo."""
        expr = simbolos.etiqueta_mina(q.fields().names())
        r = QgsPalLayerSettings()
        r.fieldName = expr
        r.isExpression = True
        f = QgsTextFormat()
        f.setSize(7)
        b = f.buffer()
        b.setEnabled(True)
        b.setSize(0.7)
        f.setBuffer(b)
        r.setFormat(f)
        r.dist = 1.5
        q.setLabeling(QgsVectorLayerSimpleLabeling(r))
        q.setLabelsEnabled(True)

    @staticmethod
    def _por_simbolo(q):
        """Leyenda de las unidades geológicas: una categoría por símbolo, «Kis – Formación … (Cretácico)», con el
        relleno oficial del SGC según su número de carta de colores (color, rayado e imagen, de los MXD de las
        planchas: carta_colores.py) o, si no trae número, con el color que le da el SGC en el KMZ o en el mapa PDF
        (el más usado entre las planchas del área). Los nombres «probables» (tomados de otra plancha con el mismo
        símbolo) llevan «?»."""
        import collections
        datos = collections.defaultdict(lambda: [0, collections.Counter(), collections.Counter(),
                                                 collections.Counter(), False])
        idx = {c: q.fields().indexOf(c) for c in ("Símbolo", "Nombre de la unidad", "Edad", "Origen del nombre",
                                                    "color_sgc")}
        # el número de la carta de colores (cada plancha lo escribe distinto: puede haber varias columnas)
        i_carta = [i for i, c in enumerate(q.fields().names()) if carta_colores.es_campo_carta(c)]
        cartas = collections.defaultdict(collections.Counter)   # símbolo -> (código, plancha) -> objetos
        i_plancha = q.fields().indexOf("Plancha")
        planchas = collections.defaultdict(collections.Counter)      # símbolo -> plancha -> objetos
        for f in q.getFeatures():
            s = f.attribute(idx["Símbolo"]) or ""
            d = datos[s]
            d[0] += 1
            if i_plancha >= 0:
                planchas[s][f.attribute(i_plancha)] += 1
            for i in i_carta:
                v = f.attribute(i)
                if v not in (None, "") and carta_colores.normalizar(v)[0]:
                    plancha = f.attribute(i_plancha) if i_plancha >= 0 else None
                    cartas[s][(carta_colores.normalizar(v)[1], plancha)] += 1
                    break
            if f.attribute(idx["color_sgc"]):
                d[1][f.attribute(idx["color_sgc"])] += 1
            if f.attribute(idx["Nombre de la unidad"]):
                d[2][f.attribute(idx["Nombre de la unidad"])] += 1
            if f.attribute(idx["Edad"]):
                d[3][f.attribute(idx["Edad"])] += 1
            if str(f.attribute(idx["Origen del nombre"]) or "").startswith("probable"):
                d[4] = True
        categorias = []
        for s in sorted(datos, key=lambda x: (x == "", x)):
            n, col, nom, edad, probable = datos[s]
            color = col.most_common(1)[0][0] if col else "#dddddd"
            sim = None
            if cartas[s]:          # relleno oficial del SGC (color, rayado, imagen) por la carta de colores
                codigo, plancha = cartas[s].most_common(1)[0][0]
                sim = carta_colores.simbolo(codigo, plancha)
            if sim is None and planchas[s]:   # sin número de carta: el relleno del MXD de la plancha por símbolo
                sim = carta_colores.simbolo_por_unidad(planchas[s].most_common(1)[0][0], s)
            if sim is None:        # sin código o fuera de la carta: el color del KMZ o del mapa PDF
                sim = QgsFillSymbol.createSimple({"color": color, "outline_color": "90,90,90,255",
                                                  "outline_width": "0.1"})
            texto = s or "(el SGC no le puso unidad: agua u otra zona)"
            if nom and nom.most_common(1)[0][0] != s:      # en la 5, la 6 y la 10 el símbolo ya es el nombre
                texto += f" – {nom.most_common(1)[0][0]}" + (" (?)" if probable else "")
            if edad:
                texto += f" · {edad.most_common(1)[0][0]}"
            categorias.append(QgsRendererCategory(s, sim, texto))
        return QgsCategorizedSymbolRenderer("Símbolo", categorias)

    @staticmethod
    def _por_clase(q, base, tipo, nombre):
        """Leyenda por «Clase» (lo que significa el código): una categoría por clase, con el color que usa el
        SGC para ella y, en las líneas, grosor según sea falla, pliegue o contacto y trazo según sea definida
        (continua), inferida o incierta (rayas), cubierta (puntos) o fotogeológica (raya y punto)."""
        import collections
        conteo, colores = collections.Counter(), collections.defaultdict(collections.Counter)
        i_clase, i_color = q.fields().indexOf("Clase"), q.fields().indexOf("color_sgc")
        campo = codigos.campo_codigo(q.fields().names())
        i_cod, cods = q.fields().indexOf(campo) if campo else -1, collections.defaultdict(collections.Counter)
        i_mapa, ocultos, sin_dibujar = q.fields().indexOf(EN_EL_MAPA), 0, "No dibujados en el mapa del SGC"
        for f in q.getFeatures():
            c = f.attribute(i_clase) or ""
            if i_mapa >= 0 and f.attribute(i_mapa) == "No":
                ocultos += 1
                continue
            conteo[c] += 1
            if i_cod >= 0:
                v = str(f.attribute(i_cod) or "")
                cods[c][v[:-2] if v.endswith(".0") else v] += 1
            if i_color >= 0 and f.attribute(i_color):
                colores[c][f.attribute(i_color)] += 1
        categorias = []
        for clase, n in conteo.most_common():
            color = colores[clase].most_common(1)[0][0] if colores[clase] else "#000000"
            s = base.clone()
            for k in range(s.symbolLayerCount()):         # el color va fijo por clase, no por objeto
                s.symbolLayer(k).setDataDefinedProperty(QgsSymbolLayer.Property.StrokeColor, QgsProperty())
            if tipo == "linea":          # triángulos, flechas y barbillas como en las planchas del SGC
                s = simbolos.linea(clase, nombre, color)
            elif simbolos.es_estructural_capa(nombre, q.fields().names()):
                s = simbolos.estructural(clase, color, q.fields().names(),
                                         cods[clase].most_common(1)[0][0] if cods[clase] else "")
            elif tipo == "punto" and simbolos.punto(clase, color) is not None:
                s = simbolos.punto(clase, color)           # minas, dataciones, fósiles
            else:
                s.setColor(QColor(color))
                capa_s = s.symbolLayer(0)
                if capa_s.layerType() == "SimpleMarker" and capa_s.properties().get("name") == "line":
                    capa_s.setStrokeColor(QColor(color))       # la raya del rumbo: solo se ve el trazo
            categorias.append(QgsRendererCategory(clase, s, f"{clase} ({n})"))
        if not ocultos:
            return QgsCategorizedSymbolRenderer("Clase", categorias)
        # los datos que el SGC dejó fuera de su mapa (por amontonados) van apagados: se encienden en la leyenda
        s = base.clone()
        s.setColor(QColor("#9a9a9a"))
        categorias.append(QgsRendererCategory(sin_dibujar, s, f"{sin_dibujar} ({ocultos})", False))
        return QgsCategorizedSymbolRenderer(
            f"if(\"{EN_EL_MAPA}\" = 'No', '{sin_dibujar}', coalesce(\"Clase\", ''))", categorias)

    # ============================================================== cierre
    def cerrar(self):
        try:
            self.ajuste.cerrar()
        except Exception:
            pass
        try:
            self.franja_version.cancelar()
        except Exception:
            pass
        if self.v_alos is not None:
            self.v_alos.soltar()
            self.v_alos = None
        for h in (self.herr_dibujo, self.herr_consulta):
            if h is not None and self.canvas.mapTool() is h:
                self.canvas.unsetMapTool(h)
        try:
            self.canvas.extentsChanged.disconnect(self._actualizar_si_pantalla)
        except TypeError:
            pass
