"""Donación y tarjeta de ORIGENIX, como en la página del curso de Sergio (gaiagraphix.com): un botón amarillo
para donar por PayPal y una tarjeta oscura con el logo de ORIGENIX y «Visítanos →». Va al final del panel y,
más corto, en la barra de mensajes cuando termina una descarga."""
import os

from qgis.core import Qgis
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QPixmap
from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

ENLACE_DONAR = "https://www.paypal.com/paypalme/sreyes0612"
ENLACE_ORIGENIX = "https://origenix.com.co"
LOGO = os.path.join(os.path.dirname(__file__), "origenix-logo.png")

_ESTILO_DONAR = ("QPushButton{background:#FFC83D;color:#1a1a1a;border:none;border-radius:10px;padding:9px 12px;"
                 "font-weight:bold;} QPushButton:hover{background:#FFD566;}")
_ESTILO_TARJETA = ("QFrame#tarjetaOrigenix{background:#0c0c0c;border-radius:12px;border:1px solid "
                   "qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #6FCF7A,stop:1 #E8873A);}")
_ESTILO_IR = ("QPushButton{background:#F0A030;color:#111;border:none;border-radius:16px;padding:8px 12px;"
              "font-weight:bold;} QPushButton:hover{background:#F5B552;}")


def abrir(url):
    QDesktopServices.openUrl(QUrl(url))


def seccion():
    """Bloque para el final del panel: botón de donar, una línea de por qué, y la tarjeta de ORIGENIX."""
    caja = QWidget()
    v = QVBoxLayout(caja)
    v.setContentsMargins(0, 8, 0, 4)
    v.setSpacing(6)

    donar = QPushButton("♥  Apoya el plugin con una donación")
    donar.setStyleSheet(_ESTILO_DONAR)
    donar.setCursor(Qt.CursorShape.PointingHandCursor)
    donar.setToolTip(ENLACE_DONAR)
    donar.clicked.connect(lambda: abrir(ENLACE_DONAR))
    v.addWidget(donar)
    nota = QLabel("El plugin es gratis. Tu donación ayuda a mantenerlo y a sumar fuentes nuevas.")
    nota.setWordWrap(True)
    nota.setStyleSheet("color:palette(mid);font-size:11px;")
    nota.setAlignment(Qt.AlignmentFlag.AlignCenter)
    v.addWidget(nota)

    tarjeta = QFrame()
    tarjeta.setObjectName("tarjetaOrigenix")
    tarjeta.setStyleSheet(_ESTILO_TARJETA)
    t = QVBoxLayout(tarjeta)
    t.setContentsMargins(12, 12, 12, 12)
    fila = QHBoxLayout()
    logo = QLabel()
    logo.setStyleSheet("background:transparent;border:none;")
    if os.path.exists(LOGO):
        logo.setPixmap(QPixmap(LOGO).scaledToHeight(84, Qt.TransformationMode.SmoothTransformation))
    fila.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
    texto = QLabel("<b style='color:#ffffff;font-size:13px'>¿Necesitas apoyo con tus trámites mineros?</b><br>"
                   "<span style='color:#c8c8c8'>ORIGENIX Ingeniería y Consultoría: formalización minera, "
                   "gestión ambiental y geociencias.</span>")
    texto.setWordWrap(True)
    texto.setStyleSheet("background:transparent;border:none;")
    fila.addWidget(texto, 1)
    t.addLayout(fila)
    ir = QPushButton("Visítanos →")
    ir.setStyleSheet(_ESTILO_IR)
    ir.setCursor(Qt.CursorShape.PointingHandCursor)
    ir.setToolTip(ENLACE_ORIGENIX)
    ir.clicked.connect(lambda: abrir(ENLACE_ORIGENIX))
    t.addWidget(ir)
    v.addWidget(tarjeta)
    return caja


def aviso_descarga(iface):
    """Mensaje corto al terminar una descarga, con los dos botones. Se cierra solo a los 20 s."""
    barra = iface.messageBar()
    m = barra.createMessage("Insumos geo Colombia",
                            "¿Le sirvió la descarga? El plugin es gratis: puede apoyarlo con una donación.")
    donar = QPushButton("♥ Donar")
    donar.setStyleSheet(_ESTILO_DONAR.replace("padding:9px 12px", "padding:3px 10px"))
    donar.clicked.connect(lambda: abrir(ENLACE_DONAR))
    m.layout().addWidget(donar)
    ir = QPushButton("Trámites mineros: ORIGENIX →")
    ir.setStyleSheet(_ESTILO_IR.replace("padding:8px 12px", "padding:3px 10px").replace("16px", "10px"))
    ir.clicked.connect(lambda: abrir(ENLACE_ORIGENIX))
    m.layout().addWidget(ir)
    barra.pushWidget(m, Qgis.MessageLevel.Info, 20)
