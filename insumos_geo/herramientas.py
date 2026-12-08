"""Herramientas de mapa del aplicativo: dibujar el área y consultar con clic."""
from qgis.core import Qgis, QgsGeometry, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsMapToolEmitPoint, QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

_POLIGONO = getattr(getattr(Qgis, "GeometryType", None), "Polygon", None)


def es_poligono(g):
    return g.type() == _POLIGONO if _POLIGONO is not None else g.type() == QgsWkbTypes.PolygonGeometry


class HerramientaDibujo(QgsMapTool):
    """Arrastrar con el botón izquierdo = mano alzada; clics = vértices. Clic derecho o doble clic
    termina, Retroceso borra el último punto, Esc cancela."""

    PASO_PX = 4

    def __init__(self, canvas, al_terminar):
        super().__init__(canvas)
        self.canvas, self.al_terminar = canvas, al_terminar
        self.banda = QgsRubberBand(canvas, _POLIGONO if _POLIGONO is not None else QgsWkbTypes.PolygonGeometry)
        self.banda.setColor(QColor(230, 30, 30, 200))
        self.banda.setFillColor(QColor(230, 30, 30, 45))
        self.banda.setWidth(2)
        self.puntos, self.arrastrando, self.ultimo_px = [], False, None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _redibujar(self, extra=None):
        pts = self.puntos + ([extra] if extra is not None else [])
        self.banda.setToGeometry(QgsGeometry.fromPolygonXY([pts]) if len(pts) >= 3 else QgsGeometry.fromPolylineXY(pts), None)

    def canvasPressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.arrastrando, self.ultimo_px = True, e.pos()
            self.puntos.append(self.toMapCoordinates(e.pos()))
            self._redibujar()

    def canvasMoveEvent(self, e):
        if not self.puntos:
            return
        if self.arrastrando:
            if (e.pos() - self.ultimo_px).manhattanLength() >= self.PASO_PX:
                self.ultimo_px = e.pos()
                self.puntos.append(self.toMapCoordinates(e.pos()))
                self._redibujar()
        else:
            self._redibujar(self.toMapCoordinates(e.pos()))

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.arrastrando = False
        elif e.button() == Qt.MouseButton.RightButton:
            self._terminar()

    def canvasDoubleClickEvent(self, e):
        self._terminar()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self._salir(None)
        elif e.key() == Qt.Key.Key_Backspace and self.puntos:
            self.puntos.pop()
            self._redibujar()

    def _terminar(self):
        pts = [p for i, p in enumerate(self.puntos) if i == 0 or p != self.puntos[i - 1]]
        if len(pts) < 3:
            return
        g = QgsGeometry.fromPolygonXY([pts]).makeValid()
        self._salir(g if es_poligono(g) and g.area() > 0 else None)

    def _salir(self, geometria):
        self.banda.reset()
        self.puntos = []
        self.al_terminar(geometria)

    def deactivate(self):
        self.banda.reset()
        super().deactivate()


class HerramientaConsulta(QgsMapToolEmitPoint):
    """Cada clic llama a `al_clic(punto_en_SRC_del_mapa)`. Esc la apaga."""

    def __init__(self, canvas, al_clic, al_salir):
        super().__init__(canvas)
        self.canvas, self.al_clic, self.al_salir = canvas, al_clic, al_salir
        self.marca = QgsRubberBand(canvas, getattr(getattr(Qgis, "GeometryType", None), "Point", None)
                                   or QgsWkbTypes.PointGeometry)
        self.marca.setColor(QColor(230, 30, 30))
        self.marca.setIconSize(12)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            p = self.toMapCoordinates(e.pos())
            self.marca.reset(getattr(getattr(Qgis, "GeometryType", None), "Point", None) or QgsWkbTypes.PointGeometry)
            self.marca.addPoint(p)
            self.al_clic(p)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.canvas.unsetMapTool(self)

    def deactivate(self):
        self.marca.reset(getattr(getattr(Qgis, "GeometryType", None), "Point", None) or QgsWkbTypes.PointGeometry)
        super().deactivate()
        self.al_salir()
