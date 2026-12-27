"""Pone en su sitio el mapa en PDF de una plancha geológica 1:100.000 del SGC.

Las planchas son rectángulos de 60 × 40 km en coordenadas planas de Gauss (origen Bogotá); en el PDF, el
recuadro del mapa mide lo mismo a escala 1:100.000 (60 × 40 cm). Se busca ese recuadro en la imagen del PDF
(líneas oscuras largas con esas medidas), se recorta y se le asignan las coordenadas de las esquinas, que se
sacan del polígono de la plancha que publica el SGC. No se deforma la imagen: el recuadro ya es un rectángulo
en esas coordenadas.
"""
import os
import re

import numpy as np
from osgeo import gdal
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsProject

ESCALA = 100000
DPI_BUSCAR = 100        # para encontrar el recuadro (rápido)
DPI_SALIDA = 200        # para la imagen final (se leen bien los rótulos)
# zonas de Gauss de Colombia: grados del meridiano de origen -> (MAGNA-SIRGAS, Datum Bogotá)
ZONAS = {80: ("EPSG:3114", None), 77: ("EPSG:3115", "EPSG:21896"), 74: ("EPSG:3116", "EPSG:21897"),
         71: ("EPSG:3117", "EPSG:21898"), 68: ("EPSG:3118", "EPSG:21899")}
ZONAS_MAGNA = {b: m for m, b in ZONAS.values() if b}      # Datum Bogotá -> MAGNA de la misma zona


def esquinas_gauss(geom4686, epsg="EPSG:3116"):
    """(E1, N1, E2, N2) de la plancha en esa zona de Gauss, redondeadas al km, y qué tan rectangular queda
    (1 = rectángulo perfecto: es la zona en la que se dibujó la plancha)."""
    g = QgsGeometry(geom4686)
    g.transform(QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4686"),
                                       QgsCoordinateReferenceSystem(epsg), QgsProject.instance()))
    b = g.boundingBox()
    r = lambda v: round(v / 1000.0) * 1000.0
    return (r(b.xMinimum()), r(b.yMinimum()), r(b.xMaximum()), r(b.yMaximum())), g.area() / b.area()


_textos = {}


def _texto_pesado(pdf):
    """Texto de un PDF cuyo dibujo es tan grande que pypdf se niega a abrirlo (la 324: 354 MB ya descomprimido; su
    límite son 75). Se descomprime aparte y a pypdf solo se le dan los bloques de texto (BT … ET), sin el dibujo.
    Sirve para leer la nota del datum; no da la posición de los rótulos. '' si tampoco se puede."""
    import zlib
    from contextlib import nullcontext
    try:
        from pypdf import PdfReader
        from pypdf.generic import DecodedStreamObject, NameObject
        try:                                             # otro tope, el del archivo: la 53 trae 75,2 MB y la 79, 116,8
            from pypdf._configuration import apply_configuration
            sin_tope = apply_configuration(maximum_declared_stream_length=max(75000000, os.path.getsize(pdf)))
        except Exception:                                # pypdf anteriores, sin esa opción
            sin_tope = nullcontext()
        with sin_tope:                                   # solo mientras se lee: pypdf lo comparten otros complementos
            pag = PdfReader(pdf).pages[0]
            partes = pag["/Contents"].get_object()
            partes = [p.get_object() for p in partes] if isinstance(partes, list) else [partes]
        bloques = []
        cola = b""                                       # un bloque puede empezar en un trozo y acabar en el otro
        for p in partes:
            filtro = p.get("/Filter")
            if filtro not in (None, "/FlateDecode", ["/FlateDecode"]):
                return ""
            d = zlib.decompressobj()
            crudo = p._data
            while crudo:                                  # de a 16 MB, para no llenar la memoria
                if filtro is None:                        # la 53 y la 79 vienen sin comprimir
                    cola, crudo = cola + crudo[:1 << 24], crudo[1 << 24:]
                else:
                    cola, crudo = cola + d.decompress(crudo, 1 << 24), d.unconsumed_tail
                fin = 0
                for m in re.finditer(rb"(?<!\S)BT\s.*?\sET(?!\S)", cola, re.S):
                    bloques.append(m.group())
                    fin = m.end()
                resto = cola[fin:]
                i = re.search(rb"(?<!\S)BT\s", resto)
                cola = resto[i.start():] if i else resto[-4:]
            cola += b"\n"
        solo_texto = DecodedStreamObject()
        solo_texto.set_data(b"\n".join(bloques))
        pag[NameObject("/Contents")] = solo_texto
        return pag.extract_text() or ""
    except Exception:
        return ""


def leer_texto(pdf):
    """(texto de la página, etiquetas de la retícula geográfica) del PDF. Cada etiqueta es (x, y, valor, eje) en
    puntos desde la esquina superior izquierda de la página (como la dibuja GDAL), con el centro del rótulo;
    valor en grados con signo (oeste y sur negativos) y eje 'lon' o 'lat'."""
    if pdf in _textos:
        return _textos[pdf]
    etiquetas = []
    try:
        from pypdf import PdfReader
        pag = PdfReader(pdf).pages[0]
        arriba, izq = float(pag.mediabox.top), float(pag.mediabox.left)

        def visitar(texto, cm, tm, fuente, tam):
            m = re.match(r"^\s*(\d{1,2})\s*[°º]\s*(\d{1,2})\s*'\s*([NSWO])\s*$", texto or "")
            if not m:
                return
            esc = (tm[0] ** 2 + tm[1] ** 2) ** 0.5 * (cm[0] ** 2 + cm[1] ** 2) ** 0.5
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
            ancho = 0.5 * tam * esc * len(texto)
            if fuente and "/Widths" in fuente:          # ancho real del rótulo con las medidas de la fuente
                w, fc = fuente["/Widths"], int(fuente.get("/FirstChar", 0))
                ancho = sum(float(w[ord(c) - fc]) if 0 <= ord(c) - fc < len(w) else 500 for c in texto) / 1000 * tam * esc
            valor = int(m.group(1)) + int(m.group(2)) / 60.0
            eje = "lon" if m.group(3) in "WO" else "lat"
            if m.group(3) in "WOS":
                valor = -valor
            etiquetas.append((x - izq + ancho / 2, arriba - y - 0.33 * tam * esc, valor, eje))

        texto = pag.extract_text(visitor_text=visitar) or ""
    except Exception:
        etiquetas = []
        texto = _texto_pesado(pdf)
    texto = texto.replace("\x00", "")          # hay fuentes de dos bytes que salen con un nulo entre letra y letra
    _textos[pdf] = (texto, etiquetas)
    return _textos[pdf]


def sistema(pdf, geom4686):
    """(EPSG del mapa, esquinas en ese sistema, aviso). La zona y el datum salen de la nota del PDF
    («origen 74°04'39,0285"» = MAGNA-SIRGAS; «74°04'51,30"» o «Internacional 1909» = Datum Bogotá); si el PDF no
    lo dice, la zona es aquella en la que la plancha es un rectángulo perfecto."""
    # sin espacios: algunos PDF separan las letras («DAT UM M AGNA» en la 87 y la 88)
    texto = re.sub(r"\s+", "", leer_texto(pdf)[0])
    alto = texto.upper()
    origenes = re.findall(r"(\d{2})\s*[°º]\s*0?4\s*['’´]\s*(\d{2})[\.,]\d+", texto)
    magna = "MAGNA" in alto or any(s == "39" for _, s in origenes)
    # «Internacional» a secas no basta: la leyenda trae «Límite Internacional» (220BIS, 239BIS, 258BIS, 277BIS)
    bogota = not magna and (re.search(r"(ESFEROIDE|ELIPSOIDE)INTERNACIONAL|INTERNACIONAL19\d\d|HAYFORD", alto) or any(s == "51" for _, s in origenes))
    grados = [int(g) for g, s in origenes if int(g) in ZONAS and (s == "39") == magna] or \
             [int(g) for g, _ in origenes if int(g) in ZONAS]
    # La nota puede nombrar varios orígenes (p. ej. la 64 cita el de Bogotá y el del Oeste): manda la forma de la
    # plancha, que solo es un rectángulo en la zona en que se dibujó; el texto solo desempata.
    rectos = {z: esquinas_gauss(geom4686, ZONAS[z][0]) for z in ZONAS}
    zona = max(ZONAS, key=lambda z: (round(rectos[z][1], 4), grados.count(z)))
    irregular = rectos[zona][1] < 0.999
    if irregular:
        # plancha recortada en el borde de dos zonas (110 Pamplona, 146 Medellín): un lado sigue el límite de zona
        # y no es recto en ninguna; la zona la dice el texto del PDF
        if grados:
            zona = max(set(grados), key=grados.count)
        if rectos[zona][1] < 0.98:
            raise RuntimeError("la forma de la plancha no corresponde a ninguna zona de coordenadas; ábrala desde el PDF")
    esquinas, rect = rectos[zona]
    aviso = ""
    if bogota and ZONAS[zona][1]:
        epsg = ZONAS[zona][1]
    else:
        epsg = ZONAS[zona][0]
        if not magna:
            aviso = ("no se pudo leer el datum en el PDF: se supuso MAGNA-SIRGAS (si el mapa está en Datum Bogotá, "
                     "queda corrido menos de 30 m)")
    return epsg, esquinas, aviso, irregular


def _lineas(oscuro, largo_min):
    """Líneas horizontales oscuras de al menos `largo_min` píxeles: [(fila, inicio, fin)], filas vecinas juntas."""
    hallado = []
    for i in np.nonzero(oscuro.sum(axis=1) >= largo_min)[0]:
        fila = oscuro[i]
        f = fila.copy()
        for s in (1, 2, 3):                       # tapar cortes de 1 a 3 píxeles
            f[:-s] |= fila[s:]
        d = np.diff(np.concatenate(([0], f.astype(np.int8), [0])))
        ini, fin = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
        k = int(np.argmax(fin - ini))
        if fin[k] - ini[k] >= largo_min:
            hallado.append((int(i), int(ini[k]), int(fin[k])))
    grupos = []
    for h in hallado:
        if grupos and h[0] - grupos[-1][-1][0] <= 2:
            grupos[-1].append(h)
        else:
            grupos.append([h])
    return [(float(np.mean([h[0] for h in g])), min(h[1] for h in g), max(h[2] for h in g)) for g in grupos]


class _SinQuejas:
    """Los PDF del SGC piden fuentes de ArcMap que no hay en el equipo; GDAL avisa (y con excepciones activas,
    falla) aunque dibuja igual con una fuente parecida. Aquí esos avisos se ignoran."""

    def __enter__(self):
        self.antes = gdal.GetUseExceptions()
        gdal.DontUseExceptions()
        gdal.PushErrorHandler("CPLQuietErrorHandler")

    def __exit__(self, *a):
        gdal.PopErrorHandler()
        if self.antes:
            gdal.UseExceptions()
        return False


def _leer(ds, ventana=None):
    """Matriz (bandas, filas, columnas) del PDF dibujado."""
    with _SinQuejas():
        a = ds.ReadAsArray(*ventana) if ventana else ds.ReadAsArray()
    if a is None:
        raise RuntimeError("no se pudo dibujar el PDF")
    return a if a.ndim == 3 else a[None, :, :]


def buscar_recuadro(pdf, ancho_m, alto_m, irregular=False):
    """(x0, y0, x1, y1) del recuadro del mapa en puntos del PDF (1/72 de pulgada)."""
    return _analizar(pdf, ancho_m, alto_m, irregular)[0]


def _analizar(pdf, ancho_m, alto_m, irregular=False):
    """(recuadro en puntos del PDF, imagen gris a DPI_BUSCAR, recuadro en píxeles, píxeles por metro).
    Plancha irregular: el recuadro se reconoce solo por el alto (40 cm); el ancho puede ser menor."""
    with _SinQuejas():
        ds = gdal.OpenEx(pdf, gdal.OF_RASTER, open_options=[f"DPI={DPI_BUSCAR}"])
    if ds is None:
        raise RuntimeError("no se pudo abrir el PDF")
    a = _leer(ds)[:3].astype(np.uint16)
    gris = a.sum(axis=0) / a.shape[0]
    ds = None
    px_m = DPI_BUSCAR / 0.0254 / ESCALA                    # píxeles por metro de terreno
    wexp, hexp = ancho_m * px_m, alto_m * px_m
    # primero solo líneas negras; si no aparece el recuadro, también líneas finas o grises (en la plancha 64
    # los bordes verticales son grises); con más líneas sale también la cuadrícula, pero el tamaño la descarta
    # primero por tamaño exacto (60 × 40 cm) con cada umbral; solo si nada coincide, por proporción
    modos = ["alto"] if irregular else ["tamano", "proporcion"]
    for modo, umbral in [(m, u) for m in modos for u in (100, 140, 175)]:
        hallado = _recuadro(gris < umbral, wexp, hexp, modo)
        if hallado:
            break
    else:
        raise RuntimeError("no se encontró el recuadro del mapa en el PDF")
    k = 72.0 / DPI_BUSCAR
    return tuple(v * k for v in hallado), gris, hallado, px_m


def _ajuste_cuadricula(gris, recuadro, esquinas, px_m, aprox_x=None):
    """Las líneas de la cuadrícula de coordenadas (cada 5 o 10 km) están en valores redondos exactos: se
    reconocen dentro del recuadro y con ellas se calcula escala y posición del mapa. Sirve aunque el PDF esté
    impreso a otra escala o su recuadro no coincida con el borde de la plancha (la 120 Bucaramanga: 1:98.500 y
    recuadro corrido). Devuelve (ax, bx, ay, by) en puntos del PDF o None."""
    x0, y0, x1, y1 = recuadro
    e1, n1, e2, n2 = esquinas
    m = 4
    sub = gris[int(y0) + m:int(y1) - m + 1, int(x0) + m:int(x1) - m + 1]
    k = 72.0 / DPI_BUSCAR

    def ajustar(pos, aprox, escala):
        """Recta pos = a·coord + b con las líneas que caen cerca de un valor redondo."""
        if len(pos) < 3:
            return None
        pos, aprox = np.array(pos, float), np.array(aprox, float)
        paso_m = np.median(np.diff(np.sort(aprox)))
        paso = min((1000, 2000, 2500, 5000, 10000), key=lambda p: abs(p - paso_m))
        if abs(paso - paso_m) > 0.15 * paso:
            return None
        coord = np.round(aprox / paso) * paso
        usar = np.abs(aprox - coord) < 0.3 * paso
        for _ in range(2):                                  # quitar líneas que no son de la cuadrícula
            if usar.sum() < 3 or len(set(coord[usar])) < usar.sum():
                return None
            a, b = np.polyfit(coord[usar], pos[usar], 1)
            resid = np.abs(pos - (a * coord + b))
            usar = usar & (resid < 1.5)
        if usar.sum() < 3 or abs(abs(a) / escala - 1) > 0.05 or resid[usar].max() > 1.5:
            return None
        return a, b

    for umbral in (140, 175):
        osc = sub < umbral
        V = [x + int(x0) + m + 0.5 for x, _, _ in _lineas(osc.T, 0.6 * (y1 - y0))]
        H = [y + int(y0) + m + 0.5 for y, _, _ in _lineas(osc, 0.6 * (x1 - x0))]
        # valor aproximado de cada línea: con la retícula si se tiene (en planchas irregulares el recuadro no mide
        # lo que la plancha), si no con el recuadro
        fx = ajustar(V, [aprox_x(x) if aprox_x else e1 + (x - x0) / (x1 - x0) * (e2 - e1) for x in V], px_m)
        fy = ajustar(H, [n2 - (y - y0) / (y1 - y0) * (n2 - n1) for y in H], px_m)
        if fx and fy:
            return fx[0] * k, fx[1] * k, fy[0] * k, fy[1] * k
    return None


def _recuadro(oscuro, wexp, hexp, modo):
    """El rectángulo de líneas oscuras con las medidas esperadas (en píxeles), o None.
    modo: 'tamano' (ancho y alto exactos), 'proporcion' (misma forma) o 'alto' (plancha irregular: alto exacto y
    ancho entre la mitad y el total; se toma el más ancho)."""
    H = _lineas(oscuro, (0.45 if modo == "alto" else 0.8) * wexp)
    V = _lineas(oscuro.T, 0.8 * hexp)

    def candidatos(tol, modo):
        mejores = []
        for i, (y1, a1, b1) in enumerate(H):
            for y2, a2, b2 in H[i + 1:]:
                dy = y2 - y1
                for j, (x1, c1, d1) in enumerate(V):
                    for x2, c2, d2 in V[j + 1:]:
                        dx = x2 - x1
                        if modo == "tamano":
                            err = max(abs(dx - wexp) / wexp, abs(dy - hexp) / hexp)
                        elif modo == "alto":
                            err = abs(dy - hexp) / hexp if 0.5 * wexp < dx < 1.05 * wexp else 1
                        else:
                            err = abs(dx / dy - wexp / hexp) / (wexp / hexp)
                        if err > tol:
                            continue
                        m = 4                                    # las 4 líneas deben cerrar el rectángulo
                        if not (a1 <= x1 + m and b1 >= x2 - m and a2 <= x1 + m and b2 >= x2 - m and
                                c1 <= y1 + m and d1 >= y2 - m and c2 <= y1 + m and d2 >= y2 - m):
                            continue
                        mejores.append((err if modo == "tamano" else -dx * dy, (x1, y1, x2, y2)))
        return sorted(mejores)

    elegidos = candidatos(0.015 if modo == "proporcion" else 0.02, modo)
    return elegidos[0][1] if elegidos else None


def _reticula(etiquetas, recuadro, esquinas, srs):
    """Ajuste con los rótulos en grados de los bordes (retícula geográfica): ((ax, bx), (ay, by)) o None por eje.
    Primero con los rótulos pegados al recuadro; si en un eje no alcanza, también con los de un marco exterior
    (la 407BIS trae un recuadro interior de 45 × 30 cm y los rótulos de latitud a 160-300 puntos, en el marco
    de la plancha completa)."""
    cerca = _reticula_en(etiquetas, recuadro, esquinas, srs, 40, 60)
    if cerca[0] and cerca[1]:
        return cerca
    lejos = _reticula_en(etiquetas, recuadro, esquinas, srs, 400, 400)
    return cerca[0] or lejos[0], cerca[1] or lejos[1]


def _reticula_en(etiquetas, recuadro, esquinas, srs, dist_lon, dist_lat):
    """_reticula con rótulos de longitud a menos de `dist_lon` puntos por fuera del borde de arriba o de abajo (por
    dentro, 40 como siempre) y de latitud a menos de `dist_lat` por fuera de los lados (por dentro, 60)."""
    x0, y0, x1, y1 = recuadro
    e1, n1, e2, n2 = esquinas
    geo = QgsCoordinateReferenceSystem("EPSG:4686" if srs.startswith("EPSG:31") else "EPSG:4218")
    plano = QgsCoordinateReferenceSystem(srs)
    a_geo = QgsCoordinateTransform(plano, geo, QgsProject.instance())
    a_plano = QgsCoordinateTransform(geo, plano, QgsProject.instance())
    from qgis.core import QgsPointXY
    pares_x, pares_y = [], []
    for x, y, valor, eje in etiquetas:
        if eje == "lon" and (y0 - dist_lon < y < y0 + 40 or y1 - 40 < y < y1 + dist_lon) and x0 - 5 < x < x1 + 5:
            borde = y0 if abs(y - y0) < abs(y - y1) else y1
            p = a_geo.transform(QgsPointXY(e1 + (x - x0) / (x1 - x0) * (e2 - e1),
                                           n2 - (borde - y0) / (y1 - y0) * (n2 - n1)))
            pares_x.append((x, a_plano.transform(QgsPointXY(valor, p.y())).x()))
        elif eje == "lat" and (x0 - dist_lat < x < x0 + 60 or x1 - 60 < x < x1 + dist_lat) and y0 - 5 < y < y1 + 5:
            borde = e1 if abs(x - x0) < abs(x - x1) else e2
            p = a_geo.transform(QgsPointXY(borde, n2 - (y - y0) / (y1 - y0) * (n2 - n1)))
            pares_y.append((y, a_plano.transform(QgsPointXY(p.x(), valor)).y()))

    def recta(pares):
        """Recta por los rótulos que caen alineados. Algunos PDF traen un rótulo repetido y corrido (la 110 tiene
        «72°50'» dos veces arriba, a 10 puntos): se prueban todas las parejas de rótulos y se queda la recta que
        más rótulos explica (a menos de 2 puntos) y con la escala más cercana a 1:100.000."""
        if len(pares) < 2:
            return None
        pos, coord = np.array([p for p, _ in pares], float), np.array([c for _, c in pares], float)
        if coord.max() - coord.min() < 5000:
            return None
        nominal = 72.0 / 0.0254 / ESCALA
        mejor = None
        for i in range(len(pos)):
            for j in range(i + 1, len(pos)):
                if abs(coord[j] - coord[i]) < 5000:
                    continue
                a = (pos[j] - pos[i]) / (coord[j] - coord[i])
                b = pos[i] - a * coord[i]
                dentro = np.abs(pos - (a * coord + b)) < 2.0
                clave = (int(dentro.sum()), -abs(abs(a) / nominal - 1))
                if mejor is None or clave > mejor[0]:
                    mejor = (clave, dentro)
        if mejor is None:
            return None
        usar = mejor[1]
        if usar.sum() < 2 or np.ptp(coord[usar]) < 5000:
            return None
        a, b = np.polyfit(coord[usar], pos[usar], 1)
        if abs(abs(a) / nominal - 1) > 0.05:
            return None
        return a, b

    return recta(pares_x), recta(pares_y)


def lado_sin_cortar(geom4686, srs, esquinas):
    """En una plancha recortada, qué lado es recto y coincide con el recuadro: 'oeste', 'este' o None."""
    g = QgsGeometry(geom4686)
    g.transform(QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4686"),
                                       QgsCoordinateReferenceSystem(srs), QgsProject.instance()))
    e1, _, e2, _ = esquinas
    xs = [p.x() for p in g.vertices()]
    medio = (e1 + e2) / 2
    oeste, este = [x for x in xs if x < medio], [x for x in xs if x >= medio]
    if oeste and max(abs(x - e1) for x in oeste) < 50:
        return "oeste"
    if este and max(abs(x - e2) for x in este) < 50:
        return "este"
    return None


def _combinar(recuadro, cuadricula, etiquetas, esquinas, srs, irregular=False, lado_recto=None):
    """Escala y posición del mapa por cada eje, con las referencias que trae el PDF:
    - el recuadro (sus bordes = las esquinas de la plancha);
    - la cuadrícula en metros (líneas cada 5 o 10 km);
    - los rótulos en grados de la retícula geográfica.
    Los PDF del SGC a veces traen una de ellas corrida: la 83 tiene la retícula 250 m fuera; la 120 tiene la
    cuadrícula 450 m fuera y el recuadro a otra escala (comprobado contra OpenStreetMap). Por eso, con tres
    referencias se toma la mediana de la escala y la mediana de la posición (la que está de acuerdo con las
    otras); con dos que no coinciden manda el recuadro y se avisa. Devuelve (ax, bx, ay, by, aviso)."""
    x0, y0, x1, y1 = recuadro
    e1, n1, e2, n2 = esquinas
    ec, nc = (e1 + e2) / 2, (n1 + n2) / 2
    ret_x, ret_y = _reticula(etiquetas, recuadro, esquinas, srs)
    avisos = []
    salida = []
    por_eje = {}                 # eje -> [escala, centro en puntos, centro en metros, referencias usadas]
    recuadro_falso = False       # el recuadro se descartó en algún eje por no tener la escala del mapa
    for eje, (marco, cuad, ret, centro) in {
        "este-oeste": (((x1 - x0) / (e2 - e1), (x0 + x1) / 2), cuadricula[:2] if cuadricula else None, ret_x, ec),
        "norte-sur": ((-(y1 - y0) / (n2 - n1), (y0 + y1) / 2), cuadricula[2:] if cuadricula else None, ret_y, nc),
    }.items():
        otras = [(nombre, f[0], f[0] * centro + f[1]) for nombre, f in (("cuadrícula", cuad), ("retícula", ret)) if f]
        if irregular and eje == "este-oeste":
            # plancha recortada: el ancho del recuadro no es el de la plancha, pero su lado sin cortar (lado_recto) sí
            # coincide con la plancha; la escala, la de la cuadrícula o, si no hay, la del alto del recuadro (40 cm)
            a_borde = cuad[0] if cuad else (y1 - y0) / (n2 - n1)
            if lado_recto == "oeste":
                cands = [("recuadro", a_borde, x0 + a_borde * (centro - e1))] + otras
            elif lado_recto == "este":
                cands = [("recuadro", a_borde, x1 - a_borde * (e2 - centro))] + otras
            elif otras:
                cands = otras
            else:
                raise RuntimeError("es una plancha recortada y no se pudieron leer sus coordenadas impresas; "
                                   "ábrala desde el PDF o cuádrela con puntos de control")
        # el recuadro solo cuenta si tiene la escala del mapa: en la 120 está dibujado a 1:101.700 mientras el mapa
        # (cuadrícula y retícula) está a 1:98.500, y su posición tampoco sirve
        elif otras and abs(marco[0] / float(np.median([o[1] for o in otras])) - 1) > 0.005:
            cands = otras
            recuadro_falso = True
        else:
            cands = [("recuadro", marco[0], marco[1])] + otras
        escalas = [c[1] for c in cands]
        centros = [c[2] for c in cands]
        m_pt = abs(float(np.median(escalas)))                   # puntos del PDF por metro
        dif = (max(centros) - min(centros)) / m_pt
        a = float(np.median(escalas))
        if len(cands) >= 3:
            c = float(np.median(centros))           # la que discrepa queda fuera sola (no hace falta avisar)
        elif len(cands) == 2 and dif <= 150:
            c = float(np.mean(centros))
        else:
            # sin mayoría: recuadro (si vale) > retícula en grados > cuadrícula en metros. En la 83 la retícula
            # estaba corrida pero el recuadro y la cuadrícula coincidían; en la 120 la cuadrícula estaba corrida y la
            # retícula coincidía con OpenStreetMap
            orden = {"recuadro": 0, "retícula": 1, "cuadrícula": 2}
            elegida = min(cands, key=lambda k: orden[k[0]])
            a, c = elegida[1], elegida[2]        # escala y posición de la misma referencia (no mezclarlas)
            if len(cands) == 2:
                avisos.append(f"en el eje {eje}, las referencias del PDF no coinciden ({dif:.0f} m): revise la "
                              "ubicación con otra capa")
        por_eje[eje] = [a, c, centro, [k[0] for k in cands]]
    # El mapa tiene la misma escala en los dos ejes. Si en un eje el recuadro no tenía la escala del mapa, tampoco
    # la tiene en el otro: la 407BIS trae un recuadro interior de 45 × 30 cm con la forma de la plancha (60 × 40
    # km) y, sin otra referencia norte-sur, salía estirada 4/3. Ese eje toma la escala del otro y se avisa.
    for eje, otro in (("este-oeste", "norte-sur"), ("norte-sur", "este-oeste")):
        if recuadro_falso and por_eje[eje][3] == ["recuadro"] and por_eje[otro][3] != ["recuadro"]:
            a, c, centro, _ = por_eje[eje]
            por_eje[eje][0] = float(np.sign(a)) * abs(por_eje[otro][0])
            avisos.append(f"el recuadro del PDF no está a la escala del mapa y en el eje {eje} no hay otra "
                          "referencia: la posición en ese eje es dudosa, cuádrela con puntos de control")
    for eje in ("este-oeste", "norte-sur"):
        a, c, centro, _ = por_eje[eje]
        salida += [a, c - a * centro]
    return (*salida, "; ".join(avisos))


def georreferenciar(pdf, geom4686, salida):
    """Escribe `salida` (GeoTIFF del recuadro del mapa, en su sistema). Devuelve (sistema, aviso)."""
    srs, (e1, n1, e2, n2), aviso, irregular = sistema(pdf, geom4686)
    esquinas = (e1, n1, e2, n2)
    lado = None
    try:
        (x0, y0, x1, y1), gris, recuadro_px, px_m = _analizar(pdf, e2 - e1, n2 - n1, irregular)
        if irregular:
            lado = lado_sin_cortar(geom4686, ZONAS_MAGNA.get(srs, srs), esquinas)
    except RuntimeError:
        if irregular:
            raise
        # el mapa dibuja menos ancho que la plancha (la 99 Villa del Rosario: 40 de 45 km, el resto es Venezuela):
        # se busca el recuadro solo por el alto y el este-oeste sale de las coordenadas impresas
        irregular = True
        (x0, y0, x1, y1), gris, recuadro_px, px_m = _analizar(pdf, e2 - e1, n2 - n1, True)
    medio = 0.5 * 72.0 / DPI_BUSCAR                     # las líneas se miden en el centro del píxel
    recuadro = (x0 + medio, y0 + medio, x1 + medio, y1 + medio)
    etiquetas = leer_texto(pdf)[1]
    # la retícula da una primera ubicación este-oeste que no depende del recuadro (sirve para reconocer las líneas
    # de la cuadrícula en las planchas recortadas)
    ret_x = _reticula(etiquetas, recuadro, esquinas, srs)[0]
    k_b = 72.0 / DPI_BUSCAR
    aprox_x = (lambda xpx: (xpx * k_b - ret_x[1]) / ret_x[0]) if ret_x else None
    cuadricula = _ajuste_cuadricula(gris, recuadro_px, esquinas, px_m, aprox_x if (irregular or aprox_x) else None)
    if cuadricula is None and aprox_x and not irregular:
        cuadricula = _ajuste_cuadricula(gris, recuadro_px, esquinas, px_m)
    *ajuste, aviso2 = _combinar(recuadro, cuadricula, etiquetas, esquinas, srs, irregular, lado)
    aviso = "; ".join(a for a in (aviso, aviso2) if a)
    k = DPI_SALIDA / 72.0
    pad = 14                                             # margen para afinar los bordes a la resolución final
    # la imagen final se dibuja con las fuentes de símbolos incrustadas (si no, GDAL pone «¢», «~», «O»… en lugar
    # de los datos estructurales); la ubicación se calculó con el PDF original, así que no cambia
    from .fuentes_pdf import con_fuentes
    with _SinQuejas():
        ds = gdal.OpenEx(con_fuentes(pdf), gdal.OF_RASTER, open_options=[f"DPI={DPI_SALIDA}"])
    c0, f0 = max(0, int(round(x0 * k)) - pad), max(0, int(round(y0 * k)) - pad)
    c1 = min(ds.RasterXSize, int(round(x1 * k)) + pad)
    f1 = min(ds.RasterYSize, int(round(y1 * k)) + pad)
    a = _leer(ds, [c0, f0, c1 - c0, f1 - f0])[:3]
    ds = None
    # bordes exactos: centro (ponderado por lo oscuro) de cada línea del recuadro, con décimas de píxel
    osc = 255.0 - a.astype(np.float32).mean(axis=0)
    m = 3 * pad

    def centro(perfil, desde, hasta):
        p = perfil[desde:hasta]
        w = np.where(p >= p.max() * 0.5, p, 0)
        return desde + float((np.arange(len(p)) * w).sum() / w.sum()) + 0.5

    col, fila = osc[m:-m, :].sum(axis=0), osc[:, m:-m].sum(axis=1)
    xi, xd = centro(col, 0, 2 * pad + 1), centro(col, len(col) - 2 * pad - 1, len(col))
    ys, yi = centro(fila, 0, 2 * pad + 1), centro(fila, len(fila) - 2 * pad - 1, len(fila))
    tx, ty = (e2 - e1) / (xd - xi), (n2 - n1) / (yi - ys)
    # recortar justo al recuadro (columna/fila entera más cercana) y ajustar el origen a ese corte
    ci, cd, fs, fi = int(round(xi)), int(round(xd)), int(round(ys)), int(round(yi))
    a = a[:, fs:fi, ci:cd]
    origen_x, origen_y = e1 + (ci - xi) * tx, n2 - (fs - ys) * ty
    # posición final: la combinación de recuadro, cuadrícula y retícula (ver _combinar)
    ax, bx, ay, by = ajuste
    p = 72.0 / DPI_SALIDA                                 # puntos por píxel de salida
    origen_x, tx = ((c0 + ci) * p - bx) / ax, p / ax
    origen_y, ty = ((f0 + fs) * p - by) / ay, -p / ay
    if os.path.exists(salida):
        os.remove(salida)
    with _SinQuejas():
        r = gdal.GetDriverByName("GTiff").Create(salida, a.shape[2], a.shape[1], 3, gdal.GDT_Byte,
                                                 ["COMPRESS=JPEG", "JPEG_QUALITY=88", "PHOTOMETRIC=YCBCR", "TILED=YES"])
        r.SetGeoTransform((origen_x, tx, 0, origen_y, 0, -ty))
        r.SetProjection(QgsCoordinateReferenceSystem(srs).toWkt())
        for b in range(3):
            r.GetRasterBand(b + 1).WriteArray(a[b])
        r.BuildOverviews("AVERAGE", [2, 4, 8, 16])
        r = None
    if not os.path.exists(salida):
        raise RuntimeError("no se pudo escribir la imagen de la plancha")
    return srs, aviso
