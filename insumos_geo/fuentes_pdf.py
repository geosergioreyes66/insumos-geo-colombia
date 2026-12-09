"""Fuentes de símbolos geológicos para los mapas PDF del SGC.

Muchos PDF de planchas hechos en ArcMap dibujan los datos estructurales, las fallas y otros signos con letras de
fuentes de símbolos (ESRI Geology USGS 95-525, ESRI Geology, la «ingeminas» del SGC…) pero no las traen
incrustadas. GDAL no las encuentra al dibujar el PDF y pone letras comunes en su lugar: «¢», «,», «~», «{», «O».

Aquí se hace una copia del PDF con esas fuentes incrustadas antes de dibujarlo. Las fuentes salen de:
1. el propio SGC, que publica varias junto a las planchas en recordcenter (se bajan una vez y quedan en caché);
2. las que ya estén en el equipo (carpeta de fuentes de ArcGIS Pro, fuentes de Windows).
El plugin no trae ninguna fuente: si no hay de dónde sacarla, el PDF se dibuja como antes."""
import os
import struct

SGC = "https://recordcenter.sgc.gov.co"
_FUENTES_SGC = "/B23/676_19MemExPl81PuertoLibertador/Mapa/Nativos/Mapa_Magna/Apoyo/Fuentes/"
# nombre de la fuente en el PDF -> archivo que publica el SGC
DEL_SGC = {
    "ingeminas": "/B12/23008010002745/mapa/nativos/Mapa_Bogota/Nativos/Apoyo/Ingeominas.ttf",
    "ESRIGeologyUSGS95-525": _FUENTES_SGC + "esri_D3.ttf",
    "ESRIGeology": _FUENTES_SGC + "esri_4B.ttf",
    "ESRIIGLFont21": _FUENTES_SGC + "esri_7A.ttf",
    "ESRIGeologyAGSO1": _FUENTES_SGC + "esri_D6.ttf",
    "ESRIArrowhead": _FUENTES_SGC + "esri_C0.ttf",
    "SGCGeoSym01": _FUENTES_SGC + "SGCGeoSym01.ttf",
    "FGDCGeoSym01": _FUENTES_SGC + "FGDCGeoSym01.ttf",
    "FGDCGeoSym02": _FUENTES_SGC + "FGDCGeoSym02.ttf",
    "FGDCGeoSym03": _FUENTES_SGC + "FGDCGeoSym03.ttf",
    "FGDCGeoSym04": _FUENTES_SGC + "FGDCGeoSym04.ttf",
    "FGDCGeoSym05": _FUENTES_SGC + "FGDCGeoSym05.ttf",
    "Tramado_MGC": _FUENTES_SGC + "Tramado_MGC.ttf",
}


def _clave(nombre):
    """Nombre comparable: sin el prefijo de subconjunto (ABCDEF+), sin espacios ni mayúsculas."""
    nombre = str(nombre or "").lstrip("/")
    if len(nombre) > 7 and nombre[6] == "+":
        nombre = nombre[7:]
    return nombre.replace(" ", "").lower()


def _nombres_ttf(ruta):
    """Nombre PostScript (6) y de familia (1) de un .ttf, leyendo solo la tabla 'name'."""
    try:
        with open(ruta, "rb") as fh:
            cab = fh.read(12)
            if len(cab) < 12:
                return set()
            n = struct.unpack(">H", cab[4:6])[0]
            tablas = fh.read(16 * n)
            for i in range(n):
                etiqueta, _, ini, largo = struct.unpack(">4sIII", tablas[16 * i:16 * i + 16])
                if etiqueta == b"name":
                    fh.seek(ini)
                    t = fh.read(largo)
                    break
            else:
                return set()
        _, cuantos, base = struct.unpack(">HHH", t[:6])
        salida = set()
        for i in range(cuantos):
            plat, cod, _, nid, largo, desde = struct.unpack(">HHHHHH", t[6 + 12 * i:18 + 12 * i])
            if nid not in (1, 4, 6):
                continue
            b = t[base + desde:base + desde + largo]
            try:
                s = b.decode("utf-16-be") if plat in (0, 3) else b.decode("latin-1")
            except UnicodeDecodeError:
                continue
            if s.strip():
                salida.add(_clave(s))
        return salida
    except (OSError, struct.error):
        return set()


def _carpetas_locales():
    carpetas = []
    try:
        import winreg
        for raiz in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(raiz, r"SOFTWARE\ESRI\ArcGISPro") as k:
                    carpetas.append(os.path.join(winreg.QueryValueEx(k, "InstallDir")[0], "Resources", "Fonts"))
            except OSError:
                pass
    except ImportError:
        pass
    carpetas.append(r"C:\Program Files\ArcGIS\Pro\Resources\Fonts")
    win = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    carpetas.append(win)
    if os.environ.get("LOCALAPPDATA"):
        carpetas.append(os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "Windows", "Fonts"))
    return [c for i, c in enumerate(carpetas) if os.path.isdir(c) and c not in carpetas[:i]]


_LOCALES = None


def _locales():
    """{nombre: ruta} de las fuentes de símbolos que ya hay en el equipo (solo ESRI y del SGC, para no leer
    cientos de fuentes de texto que GDAL ya encuentra solo)."""
    global _LOCALES
    if _LOCALES is None:
        _LOCALES = {}
        for c in _carpetas_locales():
            try:
                archivos = os.listdir(c)
            except OSError:
                continue
            for a in archivos:
                al = a.lower()
                if not al.endswith(".ttf") or not al.startswith(("esri", "ingeo", "eninco", "sgcgeo", "fgdcgeo",
                                                                  "tramado")):
                    continue
                ruta = os.path.join(c, a)
                for n in _nombres_ttf(ruta):
                    _LOCALES.setdefault(n, ruta)
    return _LOCALES


def _cache():
    try:
        from qgis.core import QgsApplication
        base = os.path.join(QgsApplication.qgisSettingsDirPath(), "cache_insumos_geo")
    except Exception:
        base = os.path.join(os.path.expanduser("~"), ".insumos_geo")
    c = os.path.join(base, "fuentes")
    os.makedirs(c, exist_ok=True)
    return c


def _bajar(ruta_sgc, destino):
    from urllib.parse import quote
    url = SGC + quote(ruta_sgc)
    try:
        from qgis.core import QgsApplication, QgsNetworkAccessManager
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtNetwork import QNetworkRequest
        if QgsApplication.instance() is None:          # fuera de QGIS (pruebas en lote)
            raise ImportError
        rep = QgsNetworkAccessManager.instance().blockingGet(QNetworkRequest(QUrl(url)))
        datos = bytes(rep.content())
    except ImportError:
        import urllib.request
        datos = urllib.request.urlopen(url, timeout=60).read()
    if len(datos) < 1000 or datos[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
        return False
    with open(destino + ".parcial", "wb") as fh:
        fh.write(datos)
    os.replace(destino + ".parcial", destino)
    return True


def buscar(nombre):
    """Ruta de un .ttf para la fuente `nombre` del PDF, o None. Primero el SGC (lo que dibujó el mapa), luego el
    equipo."""
    k = _clave(nombre)
    for n, ruta_sgc in DEL_SGC.items():
        if _clave(n) == k:
            destino = os.path.join(_cache(), os.path.basename(ruta_sgc))
            if os.path.exists(destino) or _bajar(ruta_sgc, destino):
                return destino
    return _locales().get(k)


def _sin_incrustar(lector):
    """Diccionarios de fuente TrueType sin el archivo de la fuente, en todas las páginas y formularios."""
    vistos, salida = set(), []

    def recorrer(recursos):
        recursos = recursos.get_object() if recursos is not None else None
        if not recursos:
            return
        for f in (recursos.get("/Font") or {}).values():
            fo = f.get_object()
            if id(fo) in vistos:
                continue
            vistos.add(id(fo))
            if fo.get("/Subtype") != "/TrueType" or "/FontDescriptor" not in fo:
                continue
            fd = fo["/FontDescriptor"].get_object()
            if not any(k in fd for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                salida.append((str(fo.get("/BaseFont", "")), fd))
        for x in (recursos.get("/XObject") or {}).values():
            xo = x.get_object()
            if xo.get("/Subtype") == "/Form" and id(xo) not in vistos:
                vistos.add(id(xo))
                recorrer(xo.get("/Resources"))

    for p in lector.pages:
        recorrer(p.get("/Resources"))
    return salida


def con_fuentes(pdf):
    """Ruta de una copia de `pdf` con las fuentes de símbolos incrustadas (junto al PDF, «_fuentes.pdf»), o el
    mismo `pdf` si no le falta ninguna o no hay de dónde sacarlas. Nunca falla: ante cualquier error devuelve
    `pdf`."""
    try:
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import NameObject, NumberObject, StreamObject
        salida = pdf[:-4] + "_fuentes.pdf"
        if os.path.exists(salida) and os.path.getmtime(salida) >= os.path.getmtime(pdf):
            return salida
        lector = PdfReader(pdf)
        faltan = _sin_incrustar(lector)
        if not faltan:
            return pdf
        utiles = {}
        for nombre, _ in faltan:
            k = _clave(nombre)
            if k in utiles or k.startswith(("arial", "times", "courier", "helvetica", "symbol")):
                continue
            ruta = buscar(nombre)
            if ruta:
                utiles[k] = ruta
        if not utiles:
            return pdf
        escritor = PdfWriter(clone_from=lector)
        faltan = _sin_incrustar(escritor)
        streams = {}
        for nombre, fd in faltan:
            ruta = utiles.get(_clave(nombre))
            if not ruta:
                continue
            if ruta not in streams:
                with open(ruta, "rb") as fh:
                    datos = fh.read()
                s = StreamObject()
                s.set_data(datos)
                s[NameObject("/Length1")] = NumberObject(len(datos))
                streams[ruta] = escritor._add_object(s)
            fd[NameObject("/FontFile2")] = streams[ruta]
        with open(salida + ".parcial", "wb") as fh:
            escritor.write(fh)
        os.replace(salida + ".parcial", salida)
        return salida
    except Exception:
        return pdf
