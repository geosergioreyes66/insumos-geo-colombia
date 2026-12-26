"""Carpeta temporal de esta sesión de QGIS, que se borra sola al cerrarlo (pedido de Sergio, 25 dic 2026).

Ahí quedan las capas ALOS PALSAR «temporales» y las escenas completas de la ASF, que pesan mucho (más de 100 MB cada
imagen) y solo sirven para no bajar dos veces lo mismo mientras QGIS está abierto.

- Cada sesión de QGIS tiene su carpeta y un candado (QLockFile): así otra ventana de QGIS no borra lo que se está usando.
- Si QGIS se cierra mal, la carpeta queda huérfana y se borra la próxima vez que se abra.
- La sesión se guarda en qgis.utils y no aquí, para que recargar o actualizar el plugin no borre capas que están en uso."""
import gc
import os
import shutil
import tempfile

import qgis.utils
from qgis.PyQt.QtCore import QCoreApplication, QDir, QLockFile

# QDir y no tempfile: con esta forma de la ruta QGIS reconoce la capa como temporal y avisa antes de cerrar
RAIZ = os.path.join(QDir.tempPath(), "insumos_geo_alos")
_SESION = "_insumos_geo_sesion_temporal"


def _candado(carpeta):
    c = QLockFile(carpeta + ".lock")
    c.setStaleLockTime(0)                       # solo se da por abandonado si su QGIS ya no existe
    return c


def sesion():
    """Carpeta de esta sesión de QGIS; la crea la primera vez y deja listo su borrado al cerrar."""
    actual = getattr(qgis.utils, _SESION, None)
    if actual is None:
        os.makedirs(RAIZ, exist_ok=True)
        carpeta = tempfile.mkdtemp(prefix="sesion_", dir=RAIZ)
        candado = _candado(carpeta)
        candado.tryLock(0)
        actual = (carpeta, candado)
        setattr(qgis.utils, _SESION, actual)
        QCoreApplication.instance().aboutToQuit.connect(_al_cerrar)
    os.makedirs(actual[0], exist_ok=True)
    return actual[0]


def escenas():
    """Donde quedan las escenas completas de la ASF mientras QGIS está abierto."""
    ruta = os.path.join(sesion(), "escenas")
    os.makedirs(ruta, exist_ok=True)
    return ruta


def nueva_descarga():
    """Carpeta propia para cada descarga temporal: ninguna pisa a otra que esté en el mapa."""
    return tempfile.mkdtemp(prefix="capas_", dir=sesion())


def _al_cerrar():
    carpeta, candado = getattr(qgis.utils, _SESION)
    gc.collect()                                # suelta los GeoTIFF que Python aún tenga abiertos
    shutil.rmtree(carpeta, ignore_errors=True)
    candado.unlock()                            # borra también el .lock; lo que haya quedado se borra al abrir QGIS


def limpiar_viejas():
    """Borra lo que dejaron sesiones que no cerraron bien y las escenas que guardaba la versión 1.7.0."""
    from .dem import cache
    shutil.rmtree(os.path.join(cache(), "alos_palsar"), ignore_errors=True)
    if not os.path.isdir(RAIZ):
        return
    actual = getattr(qgis.utils, _SESION, (None,))[0]
    for nombre in os.listdir(RAIZ):
        carpeta = os.path.join(RAIZ, nombre)
        if not nombre.startswith("sesion_") or not os.path.isdir(carpeta) or carpeta == actual:
            continue
        candado = _candado(carpeta)
        if candado.tryLock(0):                  # nadie la está usando
            shutil.rmtree(carpeta, ignore_errors=True)
            candado.unlock()
