"""Insumos geo Colombia: un solo panel para elegir el área (pantalla, archivo o dibujo), consultar con clic
y descargar recortados la geología, las amenazas, la geomorfología, la inundación y los DEM."""
import os

from qgis.PyQt.QtCore import QEvent, QObject, Qt, QTimer
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QDockWidget

CARPETA = os.path.dirname(__file__)


class VigilaPaneles(QObject):
    """En QGIS 4 a veces la ventana principal no le hace espacio a un panel que se abre (el nuestro, el de
    «Resultados de la identificación», el de otros complementos) y lo deja en la esquina (0,0), encima del menú
    y de Capas. Cada vez que un panel acoplado se muestra, si quedó en (0,0), se obliga a la ventana a
    acomodarlo guardando y restaurando su estado."""

    def __init__(self, ventana):
        super().__init__(ventana)
        self.ventana = ventana
        self.vistos = set()
        for d in ventana.findChildren(QDockWidget):
            self._seguir(d)
        ventana.installEventFilter(self)

    def _seguir(self, d):
        if id(d) in self.vistos:
            return
        self.vistos.add(id(d))
        d.visibilityChanged.connect(lambda visible, d=d: visible and self.revisar_pronto())
        d.topLevelChanged.connect(lambda flotante: flotante or self.revisar_pronto())

    def eventFilter(self, obj, ev):
        if obj is self.ventana and ev.type() == QEvent.Type.ChildAdded and isinstance(ev.child(), QDockWidget):
            self._seguir(ev.child())
            self.revisar_pronto()
        return False

    def revisar_pronto(self):
        QTimer.singleShot(0, self.revisar)
        QTimer.singleShot(300, self.revisar)

    def revisar(self):
        try:
            pegados = [d for d in self.ventana.findChildren(QDockWidget)
                       if d.isVisible() and not d.isFloating() and d.pos().isNull()]   # (0,0) es encima del menú
        except RuntimeError:            # un panel ya destruido
            return
        if pegados:
            self.ventana.restoreState(self.ventana.saveState())

    def soltar(self):
        self.ventana.removeEventFilter(self)


def limpiar_temporales():
    """Al abrir QGIS: borra las escenas ALOS que dejó una sesión anterior que no cerró bien."""
    try:
        from .temporal import limpiar_viejas
        limpiar_viejas()
    except Exception:                   # una limpieza que falla no puede estorbar al abrir QGIS
        pass


class InsumosGeo:
    def __init__(self, iface):
        self.iface = iface
        self.panel = None
        self.accion = None
        self.vigia = None

    def initGui(self):
        self.accion = QAction(QIcon(os.path.join(CARPETA, "icono.svg")), "Insumos geo Colombia", self.iface.mainWindow())
        self.accion.setCheckable(True)
        self.accion.setToolTip("Insumos geo Colombia: geología, amenazas, geomorfología, inundación y DEM del área")
        self.accion.toggled.connect(self.mostrar)
        self.iface.addToolBarIcon(self.accion)
        self.iface.addPluginToMenu("Insumos geo Colombia", self.accion)
        self.vigia = VigilaPaneles(self.iface.mainWindow())
        self.vigia.revisar_pronto()
        QTimer.singleShot(5000, limpiar_temporales)

    def mostrar(self, visible):
        if visible and self.panel is None:
            from .panel import PanelInsumos
            self.panel = PanelInsumos(self.iface)
            self.panel.visibilityChanged.connect(lambda v: self.accion.setChecked(v))
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.panel)
        if self.panel is not None:
            self.panel.setVisible(visible)
            if visible and self.vigia is not None:
                self.vigia.revisar_pronto()

    def unload(self):
        if self.vigia is not None:
            self.vigia.soltar()
            self.vigia.deleteLater()
            self.vigia = None
        if self.panel is not None:
            self.panel.cerrar()
            self.iface.removeDockWidget(self.panel)
            self.panel.deleteLater()
            self.panel = None
        self.iface.removePluginMenu("Insumos geo Colombia", self.accion)
        self.iface.removeToolBarIcon(self.accion)
