"""Ajuste fino de un mapa en imagen (las planchas del SGC u otro GeoTIFF) con puntos de control.

Por cada punto se hacen dos clics: primero donde está el rasgo en la imagen (un cruce de ríos, una esquina del
pueblo, una falla) y después donde debe quedar (en el mapa base, en la plancha vecina o en una capa vectorial).
- 1 punto: se corre la imagen (traslación).
- 2 puntos: se corre, se gira y se cambia la escala (transformación de semejanza).
- 3 o más: transformación afín por mínimos cuadrados; se muestra el error de cada punto para descartar los malos.
Cualquiera de las tres cabe en la geotransformación del GeoTIFF, así que se aplica sin remuestrear la imagen
(no pierde calidad). Antes del primer ajuste se guarda la ubicación original para poder volver a ella.
"""
import json
import math
import os

import numpy as np
from osgeo import gdal
from qgis.core import (Qgis, QgsCoordinateTransform, QgsMapLayerProxyModel, QgsPointXY, QgsProject, QgsRasterLayer,
                       QgsWkbTypes)
from qgis.gui import QgsCollapsibleGroupBox, QgsMapLayerComboBox, QgsMapTool, QgsRubberBand, QgsVertexMarker
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
                                 QSlider, QTableWidget, QTableWidgetItem, QVBoxLayout)

TITULO = "Insumos geo Colombia"
_LINEA = getattr(getattr(Qgis, "GeometryType", None), "Line", None) or QgsWkbTypes.LineGeometry


def _num(v, dec):
    """Número a la colombiana: 1.234,5"""
    return f"{v:,.{dec}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


# ---------------------------------------------------------------- cálculo
def estimar(origen, destino):
    """Transformación (a, b, c, d, e, f): X' = aX + bY + c, Y' = dX + eY + f, su nombre y el error de cada punto."""
    o, d = np.array(origen, float), np.array(destino, float)
    n = len(o)
    if n == 1:
        t = (1.0, 0.0, d[0, 0] - o[0, 0], 0.0, 1.0, d[0, 1] - o[0, 1])
        nombre = "traslación (1 punto: solo se corre)"
    elif n == 2:
        zo, zd = o[:, 0] + 1j * o[:, 1], d[:, 0] + 1j * d[:, 1]
        if abs(zo[1] - zo[0]) < 1e-6:
            raise ValueError("los dos puntos de la imagen están en el mismo sitio")
        s = (zd[1] - zd[0]) / (zo[1] - zo[0])                 # escala y giro
        k = zd[0] - s * zo[0]
        t = (s.real, -s.imag, k.real, s.imag, s.real, k.imag)
        nombre = (f"semejanza (2 puntos: se corre, gira {math.degrees(math.atan2(s.imag, s.real)):+.2f}° y cambia "
                  f"de escala ×{abs(s):.4f})")
    else:
        m = np.column_stack([o, np.ones(n)])
        cx, *_ = np.linalg.lstsq(m, d[:, 0], rcond=None)
        cy, *_ = np.linalg.lstsq(m, d[:, 1], rcond=None)
        t = (cx[0], cx[1], cx[2], cy[0], cy[1], cy[2])
        nombre = f"afín por mínimos cuadrados ({n} puntos)"
    a, b, c, dd, e, f = t
    pred = np.column_stack([a * o[:, 0] + b * o[:, 1] + c, dd * o[:, 0] + e * o[:, 1] + f])
    errores = np.hypot(*(pred - d).T)
    return t, nombre, errores


def _respaldo(ruta):
    return ruta + ".ubicacion_original.json"


def aplicar(ruta, t):
    """Compone la transformación con la geotransformación del GeoTIFF (sin remuestrear)."""
    if not os.path.exists(_respaldo(ruta)):
        ds = gdal.Open(ruta)
        with open(_respaldo(ruta), "w", encoding="utf-8") as fh:
            json.dump({"geotransform": list(ds.GetGeoTransform())}, fh)
        ds = None
    ds = gdal.Open(ruta, gdal.GA_Update)
    x0, px, rx, y0, ry, py = ds.GetGeoTransform()
    a, b, c, d, e, f = t
    ds.SetGeoTransform((a * x0 + b * y0 + c, a * px + b * ry, a * rx + b * py,
                        d * x0 + e * y0 + f, d * px + e * ry, d * rx + e * py))
    ds = None


def restaurar(ruta):
    if not os.path.exists(_respaldo(ruta)):
        return False
    with open(_respaldo(ruta), encoding="utf-8") as fh:
        gt = json.load(fh)["geotransform"]
    ds = gdal.Open(ruta, gdal.GA_Update)
    ds.SetGeoTransform(gt)
    ds = None
    os.remove(_respaldo(ruta))
    return True


# ---------------------------------------------------------------- herramienta de mapa
class HerramientaPuntos(QgsMapTool):
    """Clic 1: el punto en la imagen; clic 2: dónde debe quedar. Retroceso quita el último; Esc cancela el par a
    medio hacer. Si el usuario tiene activado el autoensamblado (snapping), el clic se pega a las capas."""

    def __init__(self, canvas, al_par, al_quitar, al_salir):
        super().__init__(canvas)
        self.canvas, self.al_par, self.al_quitar, self.al_salir = canvas, al_par, al_quitar, al_salir
        self.pendiente = None
        self.marca = None
        self.guia = QgsRubberBand(canvas, _LINEA)
        self.guia.setColor(QColor(230, 120, 0, 200))
        self.guia.setWidth(1)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _punto(self, e):
        try:
            r = self.canvas.snappingUtils().snapToMap(e.pos())
            if r.isValid():
                return r.point()
        except Exception:
            pass
        return self.toMapCoordinates(e.pos())

    def canvasMoveEvent(self, e):
        if self.pendiente is not None:
            self.guia.reset(_LINEA)
            self.guia.addPoint(self.pendiente)
            self.guia.addPoint(self._punto(e))

    def canvasReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        p = self._punto(e)
        if self.pendiente is None:
            self.pendiente = p
            self.marca = _marca(self.canvas, p, True)
        else:
            self.guia.reset(_LINEA)
            self.al_par(self.pendiente, p, self.marca)
            self.pendiente, self.marca = None, None

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape and self.pendiente is not None:
            self._cancelar_pendiente()
        elif e.key() == Qt.Key.Key_Backspace:
            if self.pendiente is not None:
                self._cancelar_pendiente()
            else:
                self.al_quitar()

    def _cancelar_pendiente(self):
        self.guia.reset(_LINEA)
        if self.marca is not None:
            self.canvas.scene().removeItem(self.marca)
        self.pendiente, self.marca = None, None

    def deactivate(self):
        self._cancelar_pendiente()
        super().deactivate()
        self.al_salir()


def _marca(canvas, p, es_origen):
    m = QgsVertexMarker(canvas)
    m.setCenter(p)
    m.setIconType(QgsVertexMarker.IconType.ICON_X if es_origen else QgsVertexMarker.IconType.ICON_CROSS)
    m.setColor(QColor(220, 20, 20) if es_origen else QColor(0, 150, 60))
    m.setIconSize(14)
    m.setPenWidth(3)
    return m


# ---------------------------------------------------------------- sección del panel
class SeccionAjuste(QgsCollapsibleGroupBox):
    def __init__(self, iface, prop_clave):
        super().__init__("5. Ajustar un mapa con puntos de control")
        self.iface, self.canvas, self.prop_clave = iface, iface.mapCanvas(), prop_clave
        self.pares = []           # (origen, destino) en el SRC del mapa, y sus dibujos
        self.dibujos = []
        self.herramienta = None
        self.herr_anterior = None
        v = QVBoxLayout(self)
        ayuda = QLabel("Para cuadrar una plancha (u otra imagen) si quedó corrida. Por cada punto: <b>clic 1</b> en "
                       "un rasgo de la imagen (cruce de ríos, esquina del pueblo, falla) y <b>clic 2</b> donde debe "
                       "quedar (en el mapa base, la plancha vecina o una capa). 1 punto corre la imagen, 2 la corren, "
                       "giran y escalan, 3 o más hacen un ajuste afín. Retroceso: quitar el último · Esc: cancelar.")
        ayuda.setWordWrap(True)
        v.addWidget(ayuda)
        self.combo = QgsMapLayerComboBox()
        filtro = getattr(getattr(Qgis, "LayerFilter", None), "RasterLayer", None)
        self.combo.setFilters(filtro if filtro is not None else QgsMapLayerProxyModel.RasterLayer)
        self.combo.layerChanged.connect(self._capa_cambio)
        fila = QHBoxLayout()
        fila.addWidget(QLabel("Imagen:"))
        fila.addWidget(self.combo, 1)
        v.addLayout(fila)
        fila = QHBoxLayout()
        fila.addWidget(QLabel("Transparencia:"))
        self.opacidad = QSlider(Qt.Orientation.Horizontal)
        self.opacidad.setRange(0, 90)
        self.opacidad.setToolTip("Para ver debajo el mapa base o la otra capa mientras marca los puntos")
        self.opacidad.valueChanged.connect(self._opacidad)
        fila.addWidget(self.opacidad, 1)
        v.addLayout(fila)
        fila = QHBoxLayout()
        self.b_marcar = QPushButton("✚ Marcar puntos")
        self.b_marcar.setCheckable(True)
        self.b_marcar.toggled.connect(self._marcar)
        self.b_quitar = QPushButton("Quitar último")
        self.b_quitar.clicked.connect(self._quitar_ultimo)
        self.b_borrar = QPushButton("Borrar todos")
        self.b_borrar.clicked.connect(self.borrar)
        for b in (self.b_marcar, self.b_quitar, self.b_borrar):
            fila.addWidget(b)
        v.addLayout(fila)
        self.tabla = QTableWidget(0, 3)
        self.tabla.setHorizontalHeaderLabels(["Punto", "Se mueve (m)", "Error (m)"])
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tabla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabla.setMinimumHeight(110)
        v.addWidget(self.tabla)
        self.info = QLabel("<i>Sin puntos.</i>")
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        fila = QHBoxLayout()
        self.b_aplicar = QPushButton("✔ Aplicar ajuste")
        self.b_aplicar.clicked.connect(self._aplicar)
        self.b_deshacer = QPushButton("↺ Volver a la ubicación original")
        self.b_deshacer.clicked.connect(self._deshacer)
        fila.addWidget(self.b_aplicar)
        fila.addWidget(self.b_deshacer)
        v.addLayout(fila)
        self.setCollapsed(True)
        self._elegir_plancha()
        self._actualizar()

    # ------------------------------------------------------------ capa
    def _elegir_plancha(self):
        for capa in QgsProject.instance().mapLayers().values():
            if isinstance(capa, QgsRasterLayer) and str(capa.customProperty(self.prop_clave) or "").startswith("plancha:"):
                self.combo.setLayer(capa)
                return

    def capa(self):
        c = self.combo.currentLayer()
        return c if isinstance(c, QgsRasterLayer) else None

    def _ruta(self):
        c = self.capa()
        if c is None:
            return None
        r = c.source().split("|")[0]
        return r if os.path.splitext(r)[1].lower() in (".tif", ".tiff") and os.path.exists(r) else None

    def _capa_cambio(self, *_):
        self.borrar()
        c = self.capa()
        self.opacidad.blockSignals(True)
        self.opacidad.setValue(int(round((1 - (c.renderer().opacity() if c and c.renderer() else 1)) * 100)))
        self.opacidad.blockSignals(False)
        self._actualizar()

    def _opacidad(self, v):
        c = self.capa()
        if c and c.renderer():
            c.renderer().setOpacity(1 - v / 100.0)
            c.triggerRepaint()

    # ------------------------------------------------------------ puntos
    def _marcar(self, activo):
        if activo:
            if self.capa() is None:
                QMessageBox.information(self, TITULO, "Elija primero la imagen que quiere ajustar.")
                self.b_marcar.setChecked(False)
                return
            self.herr_anterior = self.canvas.mapTool()
            self.herramienta = HerramientaPuntos(self.canvas, self._nuevo_par, self._quitar_ultimo,
                                                 lambda: self.b_marcar.setChecked(False))
            self.canvas.setMapTool(self.herramienta)
            self.iface.messageBar().pushMessage(
                TITULO, "Clic 1: el rasgo en la imagen · clic 2: dónde debe quedar. Retroceso quita el último.",
                Qgis.MessageLevel.Info, 10)
        elif self.herramienta is not None and self.canvas.mapTool() is self.herramienta:
            self.canvas.unsetMapTool(self.herramienta)
            if self.herr_anterior is not None:
                self.canvas.setMapTool(self.herr_anterior)
            else:
                self.iface.actionPan().trigger()          # dejar la mano para mover el mapa

    def _nuevo_par(self, origen, destino, marca_origen):
        linea = QgsRubberBand(self.canvas, _LINEA)
        linea.setColor(QColor(230, 120, 0))
        linea.setWidth(2)
        linea.addPoint(origen)
        linea.addPoint(destino)
        self.pares.append((QgsPointXY(origen), QgsPointXY(destino)))
        self.dibujos.append((marca_origen, _marca(self.canvas, destino, False), linea))
        self._actualizar()

    def _quitar_ultimo(self):
        if self.pares:
            self.pares.pop()
            self._borrar_dibujo(self.dibujos.pop())
            self._actualizar()

    def _borrar_dibujo(self, d):
        for item in d:
            if isinstance(item, QgsRubberBand):
                item.reset(_LINEA)
            self.canvas.scene().removeItem(item)

    def borrar(self, *_):
        for d in self.dibujos:
            self._borrar_dibujo(d)
        self.pares, self.dibujos = [], []
        self._actualizar()

    def _en_capa(self):
        """Pares en el SRC de la imagen."""
        c = self.capa()
        tr = QgsCoordinateTransform(self.canvas.mapSettings().destinationCrs(), c.crs(), QgsProject.instance())
        return [(tr.transform(o), tr.transform(d)) for o, d in self.pares]

    def _actualizar(self):
        ruta = self._ruta()
        self.b_aplicar.setEnabled(bool(self.pares) and ruta is not None)
        self.b_deshacer.setEnabled(ruta is not None and os.path.exists(_respaldo(ruta)))
        self.tabla.setRowCount(len(self.pares))
        if not self.pares or self.capa() is None:
            self.info.setText("<i>Sin puntos.</i>" if self.capa() is not None or not self.pares else "")
            return
        pares = self._en_capa()
        try:
            t, nombre, errores = estimar([(o.x(), o.y()) for o, _ in pares], [(d.x(), d.y()) for _, d in pares])
        except ValueError as e:
            self.info.setText(f"<span style='color:#a33'>{e}</span>")
            self.b_aplicar.setEnabled(False)
            return
        for i, ((o, d), err) in enumerate(zip(pares, errores)):
            for j, txt in enumerate((str(i + 1), _num(math.hypot(d.x() - o.x(), d.y() - o.y()), 0),
                                     "—" if len(pares) < 3 else _num(err, 1))):
                item = QTableWidgetItem(txt)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if j == 2 and len(pares) >= 3 and err > 2 * max(np.median(errores), 1):
                    item.setForeground(QColor(200, 30, 30))       # punto sospechoso
                self.tabla.setItem(i, j, item)
        texto = f"Ajuste: <b>{nombre}</b>."
        if len(pares) >= 3:
            texto += (f" Error medio cuadrático: <b>{_num(math.sqrt(float(np.mean(errores ** 2))), 1)} m</b>"
                      " (en rojo los puntos que no encajan: quítelos o vuelva a marcarlos).")
        if ruta is None:
            texto += "<br><span style='color:#a33'>Solo se pueden ajustar imágenes GeoTIFF (.tif).</span>"
        self.info.setText(texto)

    # ------------------------------------------------------------ aplicar
    def _recargar(self, capa, ruta, accion):
        """Quita la capa del proyecto (Windows no deja escribir un archivo abierto), hace `accion` y la vuelve a
        poner igual: mismo nombre, sitio en el árbol, visibilidad, transparencia y propiedades."""
        raiz = QgsProject.instance().layerTreeRoot()
        nodo = raiz.findLayer(capa.id())
        padre = nodo.parent() if nodo else raiz
        pos = padre.children().index(nodo) if nodo else 0
        visible = nodo.isVisible() if nodo else True
        nombre, opac, meta = capa.name(), capa.renderer().opacity() if capa.renderer() else 1.0, capa.metadata()
        props = {k: capa.customProperty(k) for k in capa.customPropertyKeys()}
        QgsProject.instance().removeMapLayer(capa.id())
        accion(ruta)
        nueva = QgsRasterLayer(ruta, nombre)
        if nueva.renderer():
            nueva.renderer().setOpacity(opac)
        nueva.setMetadata(meta)
        for k, val in props.items():
            nueva.setCustomProperty(k, val)
        QgsProject.instance().addMapLayer(nueva, False)
        padre.insertLayer(pos, nueva).setItemVisibilityChecked(visible)
        self.combo.setLayer(nueva)
        return nueva

    def _aplicar(self):
        capa, ruta = self.capa(), self._ruta()
        if capa is None or ruta is None or not self.pares:
            return
        pares = self._en_capa()
        t, nombre, errores = estimar([(o.x(), o.y()) for o, _ in pares], [(d.x(), d.y()) for _, d in pares])
        self.b_marcar.setChecked(False)
        try:
            self._recargar(capa, ruta, lambda r: aplicar(r, t))
        except Exception as e:
            QMessageBox.warning(self, TITULO, f"No se pudo ajustar la imagen: {e}")
            return
        self.borrar()
        self.iface.messageBar().pushMessage(
            TITULO, f"Imagen ajustada ({nombre}). Si no quedó bien, «Volver a la ubicación original».",
            Qgis.MessageLevel.Success, 8)

    def _deshacer(self):
        capa, ruta = self.capa(), self._ruta()
        if capa is None or ruta is None:
            return
        self.b_marcar.setChecked(False)
        self._recargar(capa, ruta, restaurar)
        self.borrar()
        self.iface.messageBar().pushMessage(TITULO, "La imagen volvió a su ubicación original.",
                                            Qgis.MessageLevel.Info, 6)

    def cerrar(self):
        self.b_marcar.setChecked(False)
        self.borrar()
