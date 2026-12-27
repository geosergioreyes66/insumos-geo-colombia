"""Descarga en segundo plano: un GeoPackage con una tabla por capa (recortada al área, con área o
longitud), la tabla del área de trabajo y un GeoTIFF recortado por cada DEM."""
import datetime
import json
import os
import tempfile

from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCoordinateTransformContext,
                       QgsDistanceArea, QgsFeature, QgsField, QgsGeometry, QgsLayerMetadata,
                       QgsMessageLog, QgsPointXY, QgsProject, QgsTask, QgsVectorFileWriter, QgsVectorLayer, QgsWkbTypes)

from qgis.PyQt.QtCore import pyqtSignal

from . import dem as modulo_dem
from .red import pedir
from .servicios import SRC, ErrorServicio, definicion, partes_en, poligono_esri, post_json

# QgsField acepta QMetaType.Type solo desde QGIS 3.38; en 3.34 y 3.36 exige QVariant.Type, aunque PyQt5 también
# tenga QMetaType («QgsField(): argument 2 has unexpected type 'Type'», reporte del 9 dic 2026).
if Qgis.QGIS_VERSION_INT >= 33800:
    from qgis.PyQt.QtCore import QMetaType
    _DOUBLE, _TEXTO = QMetaType.Type.Double, QMetaType.Type.QString
else:
    from qgis.PyQt.QtCore import QVariant
    _DOUBLE, _TEXTO = QVariant.Double, QVariant.String


def _numero(v):
    """Número de plancha como texto limpio ('83', no '83.0')."""
    s = str(v).strip()
    return s[:-2] if s.endswith(".0") else s


def _tipo_geom(g):
    """'poligono', 'linea' o 'punto' (sirve en QGIS 3 y 4)."""
    nombre = QgsWkbTypes.displayString(QgsWkbTypes.flatType(g.wkbType())).lower()
    return "poligono" if "polygon" in nombre else "linea" if "line" in nombre else "punto" if "point" in nombre else ""


def _partes_del_tipo(g, tipo):
    """Tras recortar, deja solo las partes del tipo original (un recorte puede dejar puntos o líneas sueltas)."""
    if g is None or g.isEmpty():
        return None
    if _tipo_geom(g) == tipo:
        return g
    partes = [p for p in g.asGeometryCollection() if _tipo_geom(p) == tipo]
    return QgsGeometry.collectGeometry(partes) if partes else None


def _unir_campos_por_mayusculas(j):
    """Las capas juntadas de varias planchas pueden traer el mismo campo escrito distinto («NMG» en una, «nmg» en
    otra). En memoria son dos campos, pero el GeoPackage no distingue mayúsculas y la tabla no se puede crear
    («A field with the same name already exists»). Se deja el primer nombre y se pasan a él los valores."""
    canon = {}
    for k in j["campos"]:
        canon.setdefault(k.strip().lower(), k)
    j["campos"] = list(dict.fromkeys(canon[k.strip().lower()] for k in j["campos"]))
    for _, _, a, _ in j["objetos"]:
        for k in [k for k in a if not k.startswith("__") and canon.get(k.strip().lower(), k) != k]:
            v, c = a.pop(k), canon[k.strip().lower()]
            if a.get(c, "") == "":
                a[c] = v


class TareaDescarga(QgsTask):
    paso = pyqtSignal(str)      # qué está haciendo, para mostrarlo debajo de la barra

    def __init__(self, capas, dems, area4686, texto_area, ruta_gpkg, crs_salida, con_pdf=False, agregar=False):
        """agregar=True: si el GeoPackage ya existe (misma área), se le agregan o reemplazan solo las tablas de
        estas capas y se conservan las que ya tenía (bajar geología y después fallas deja las dos)."""
        super().__init__("Insumos geo: descarga", QgsTask.Flag.CanCancel)
        self.capas, self.dems, self.area, self.texto_area = capas, dems, area4686, texto_area
        self.ruta, self.crs, self.con_pdf, self.agregar = ruta_gpkg, crs_salida, con_pdf, agregar
        self.hechas = {}        # clave -> (n objetos, valores presentes del campo de estilo)
        self.urls = {}          # clave -> URL cuya leyenda vale para el estilo (capas repartidas en partes)
        self.tifs = {}          # clave dem -> (ruta, nivel, resolución m)
        self.imagenes = {}      # clave imagen -> (ruta GeoTIFF, ruta leyenda PNG o None)
        self.pdfs = []          # PDF guardados (planchas)
        self.planchas = []      # (número, GeoTIFF del mapa de la plancha puesto en su sitio)
        self._marcos = {}       # número de plancha -> polígono completo (sin recortar) en EPSG:4686
        self.rumbos_gdb = {}    # plancha -> rumbos de su geodatabase vieja, para los puntos del KMZ (_completar_rumbos)
        self.kmz_dibujo = []    # (plancha, capa, tif, clave del catálogo): dibujo oficial del SGC sacado del KMZ, como imagen
        self.kmz = []           # (tabla, nombre, tipo, n objetos, clave del catálogo): mapa editable de planchas
        self.errores = []       # lo que falló
        self.avisos = []        # lo que hay que saber, sin que nada haya fallado («Tenga en cuenta» del panel)
        self.al_terminar = None
        self._tramo = (0, 1)    # (capas ya hechas, total): la parte de la barra que le toca a la capa actual
        self._plancha = ""      # «Plancha 346 (2 de 3)»
        # con_pdf="mapa" («Ver en el mapa»): solo el mapa de cada plancha, sin la memoria. cache_pdf: carpeta donde
        # se guarda una copia de cada PDF bajado, para no volver a bajarlo en la vista siguiente
        self.cache_pdf = None

    # -------------------------------------------------------------- utilidades
    def _va_en(self, n, i, total):
        """Empieza la plancha n (la número i de total). Con planchas solo en PDF una capa tarda minutos: sin esto la barra
        se quedaba quieta y parecía que el plugin se había pegado (26 dic 2026)."""
        k, pasos = self._tramo
        self.setProgress(100.0 * (k + (i - 1) / max(total, 1)) / pasos)
        self._plancha = f"Plancha {n} ({i} de {total})"
        self.paso.emit(f"{self._plancha}: buscando el mapa editable…")

    def _haciendo(self, texto):
        if self._plancha:
            self.paso.emit(f"{self._plancha}: {texto}")

    def _escribir(self, capa_mem, tabla, primera):
        op = QgsVectorFileWriter.SaveVectorOptions()
        op.driverName = "GPKG"
        op.layerName = tabla
        op.fileEncoding = "UTF-8"
        if not primera:
            op.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
        res = QgsVectorFileWriter.writeAsVectorFormatV3(capa_mem, self.ruta, QgsCoordinateTransformContext(), op)
        if res[0] != QgsVectorFileWriter.WriterError.NoError:
            raise RuntimeError(f"no se pudo escribir la tabla {tabla}: {res[1]}")

    def _medidor(self):
        da = QgsDistanceArea()
        da.setSourceCrs(SRC, QgsProject.instance().transformContext())
        da.setEllipsoid("GRS80")
        return da

    # -------------------------------------------------------------- trabajo
    def run(self):
        try:
            existe = os.path.exists(self.ruta)
            if existe and not self.agregar:
                os.remove(self.ruta)
                existe = False
            a_salida = QgsCoordinateTransform(SRC, self.crs, QgsProject.instance())
            da = self._medidor()
            # 1) área de trabajo
            zona = QgsVectorLayer("MultiPolygon", "area_de_trabajo", "memory")
            zona.setCrs(self.crs)
            zona.dataProvider().addAttributes([QgsField("origen", _TEXTO), QgsField("area_ha", _DOUBLE),
                                               QgsField("fecha", _TEXTO)])
            zona.updateFields()
            g = QgsGeometry(self.area)
            g.transform(a_salida)
            g.convertToMultiType()
            f = QgsFeature(zona.fields())
            f.setGeometry(g)
            f.setAttributes([self.texto_area[:250], round(da.measureArea(self.area) / 1e4, 4),
                             datetime.date.today().isoformat()])
            zona.dataProvider().addFeatures([f])
            self._escribir(zona, "area_de_trabajo", not existe)
            pasos = len(self.capas) + len(self.dems)
            self.poligono_esri = poligono_esri(self.area)
            env = None
            # 2) capas vectoriales
            for k, capa in enumerate(self.capas):
                if self.isCanceled():
                    return False
                self._tramo, self._plancha = (k, pasos), ""
                self.paso.emit(f"{capa['nombre']}…")
                try:
                    if capa.get("tipo") == "imagen":
                        self._imagen(capa)
                    elif capa.get("tipo") == "kmz":
                        # geología y estructural salen de los mismos KMZ: si se marcaron las dos, una sola pasada
                        kmz = [c for c in self.capas if c.get("tipo") == "kmz"]
                        if capa is kmz[0]:
                            self._kmz(kmz, a_salida, da)
                    else:
                        self._capa(capa, env, a_salida, da)
                except Exception as e:
                    self.errores.append(f"{capa['nombre']}: {e}")
                self.setProgress(100.0 * (k + 1) / pasos)
            # 3) DEM
            base = os.path.splitext(self.ruta)[0]
            for k, d in enumerate(self.dems):
                if self.isCanceled():
                    return False
                self.paso.emit(f"{d['nombre']}…")
                try:
                    tif = f"{base}_{d['clave']}.tif"
                    z, res = modulo_dem.armar_dem(d, self.area, tif, self.crs, self.isCanceled)
                    self.tifs[d["clave"]] = (tif, z, res)
                except Exception as e:
                    self.errores.append(f"{d['nombre']}: {e}")
                self.setProgress(100.0 * (len(self.capas) + k + 1) / pasos)
            return True
        except Exception as e:
            self.errores.append(str(e))
            return False

    def _imagen(self, capa):
        from . import imagen
        tif = f"{os.path.splitext(self.ruta)[0]}_{capa['clave']}.tif"
        imagen.bajar_imagen(capa, self.area, tif, self.crs)
        png = None
        try:
            filas = imagen.leyenda(capa)
            if filas:
                png = imagen.dibujar_leyenda(capa["nombre"], filas, tif[:-4] + "_leyenda.png")
        except Exception:
            pass                                   # sin leyenda la imagen sirve igual
        self.imagenes[capa["clave"]] = (tif, png)

    def _bajar_objetos(self, url, defin):
        """GeoJSON (lista de features) de lo que hay de una capa dentro del área."""
        url += "/query"
        # filtro con la forma real del área (no su rectángulo): en áreas largas, como un buffer de vía, trae
        # muchísimo menos; se manda por POST para no pasar el límite de largo de la URL
        filtro = {"geometry": self.poligono_esri, "geometryType": "esriGeometryPolygon", "inSR": "4686",
                  "spatialRel": "esriSpatialRelIntersects", "where": "1=1"}
        ids = sorted(post_json(url, dict(filtro, returnIdsOnly="true", f="json")).get("objectIds") or [])
        simplificar = {} if "Point" in defin.get("geometryType", "") else {"maxAllowableOffset": "0.00002"}  # ≈2 m
        feats, i, tanda = [], 0, 100
        while i < len(ids):                       # por identificadores: sirve con y sin paginación
            if self.isCanceled():
                return feats
            lote = ids[i:i + tanda]
            try:
                p = post_json(url, dict(simplificar, objectIds=",".join(map(str, lote)), outFields="*", outSR="4686",
                                        f="geojson"))
            except ErrorServicio:
                if tanda > 5:                      # demoró o falló: reintentar con la mitad
                    tanda //= 2
                    continue
                raise
            feats.extend(p.get("features", []))
            i += len(lote)
        return feats

    def _capa(self, capa, env, a_salida, da):
        b = self.area.boundingBox()
        urls = partes_en(capa, b.xMinimum(), b.yMinimum(), b.xMaximum(), b.yMaximum())
        if not urls:
            raise RuntimeError("no hay mapa de esta serie en el área (fuera de los departamentos publicados)")
        feats, url_estilo, fallos = [], None, []
        for u in urls:
            try:
                nuevos = self._bajar_objetos(u, definicion(dict(capa, url=u)))
            except ErrorServicio as e:
                fallos.append(str(e))
                continue
            if nuevos and url_estilo is None:
                url_estilo = u
            feats += nuevos
        if not feats:
            raise RuntimeError(fallos[0] if fallos else "sin objetos en esta área")
        self.urls[capa["clave"]] = url_estilo
        defin = definicion(dict(capa, url=url_estilo))
        tmp = os.path.join(tempfile.gettempdir(), f"insumos_{capa['clave']}.geojson")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"type": "FeatureCollection", "features": feats}, fh)
        crudo = QgsVectorLayer(tmp, "crudo", "ogr")
        tipo = {"esriGeometryPolygon": "poligono", "esriGeometryPolyline": "linea"}.get(defin.get("geometryType"), "punto")
        wkb = {"poligono": "MultiPolygon", "linea": "MultiLineString", "punto": "MultiPoint"}[tipo]
        medida = {"poligono": "AREA_HA", "linea": "LONG_KM"}.get(tipo)
        if medida and medida in crudo.fields().names():      # el servicio ya trae un campo con ese nombre
            medida += "_REC"
        sal = QgsVectorLayer(wkb, capa["clave"], "memory")
        sal.setCrs(self.crs)                     # vale también para SRC sin código EPSG (definidos por el usuario)
        campos = [c for c in crudo.fields() if c.name().lower() != "fid"]
        sal.dataProvider().addAttributes(campos + ([QgsField(medida, _DOUBLE)] if medida else []))
        sal.updateFields()
        campo_estilo = ((defin.get("drawingInfo") or {}).get("renderer") or {}).get("field1")
        valores, nuevas = set(), []
        for f in crudo.getFeatures():
            g = f.geometry()
            if g is None or g.isEmpty() or not g.intersects(self.area):
                continue
            if capa.get("pdf") and capa.get("titulo") in crudo.fields().names():
                self._marcos[_numero(f[capa["titulo"]])] = QgsGeometry(g)
            if tipo != "punto":
                g = _partes_del_tipo(g.intersection(self.area), tipo)
                if g is None:
                    continue
            atr = [f[c.name()] for c in campos]
            if medida and medida.startswith("AREA_HA"):
                atr.append(round(da.measureArea(g) / 1e4, 4))
            elif medida and medida.startswith("LONG_KM"):
                atr.append(round(da.measureLength(g) / 1e3, 4))
            g.transform(a_salida)
            g.convertToMultiType()
            nf = QgsFeature(sal.fields())
            nf.setGeometry(g)
            nf.setAttributes(atr)
            nuevas.append(nf)
            if campo_estilo and campo_estilo in crudo.fields().names():
                valores.add(str(f[campo_estilo]))
        if not nuevas:
            raise RuntimeError("ningún objeto dentro del área")
        sal.dataProvider().addFeatures(nuevas)
        self._escribir(sal, capa["clave"], False)
        self.hechas[capa["clave"]] = (len(nuevas), valores)
        if self.con_pdf and capa.get("pdf"):
            self._pdfs(capa, nuevas)

    def _pdfs(self, capa, objetos):
        """Guarda los PDF enlazados (mapa y memoria de cada plancha) en una carpeta junto al GeoPackage."""
        carpeta = os.path.splitext(self.ruta)[0] + "_planchas_pdf"
        os.makedirs(carpeta, exist_ok=True)
        titulo = capa.get("titulo")
        objetos = list(objetos)
        for i, f in enumerate(objetos, 1):
            n = _numero(f[titulo]) if titulo in f.fields().names() else str(f.id())
            self._va_en(n, i, len(objetos))
            for campo, tipo in capa["pdf"]:
                if self.isCanceled():
                    return
                # .strip(): en la base del SGC algunos enlaces terminan en espacio (planchas 87 y 88) y así el
                # servidor devuelve una página de error en vez del PDF
                url = str(f[campo] or "").strip() if campo in f.fields().names() else ""
                if not url.startswith("http") or (self.con_pdf == "mapa" and tipo != "mapa"):
                    continue
                # el mapa: si el SGC ya lo publica georreferenciado, ese (ubicación oficial); si no, el escaneado
                if tipo == "mapa" and self._pdf_georref_sgc(n):
                    continue
                ruta = os.path.join(carpeta, f"plancha_{n}_{tipo}.pdf")
                if not self._bajar_pdf(url, ruta):
                    self.errores.append(f"PDF {tipo} de la plancha {n}: no se pudo bajar")
                    continue
                self.pdfs.append(ruta)
                if tipo == "mapa" and n in self._marcos:
                    self._poner_en_sitio(n, ruta)

    def _capa_kmz(self, n, ruta, carpeta, c, por_parte, juntas, dudosas):
        """Una capa del KMZ de la plancha n: colores, rumbos e íconos, y sus objetos sumados a 'juntas'."""
        from . import kmz_plancha
        if kmz_plancha.parte(c["nombre"]) not in por_parte:
            return                        # parte no pedida (p. ej. solo la estructural): ni se procesa
        if c["tipo"] == "poligono":
            if kmz_plancha.colores_sin_uso(c["objetos"]):
                # el KMZ trae las unidades de un solo color o transparentes: el color verdadero sale de
                # la imagen del mapa que viene en el mismo KMZ
                try:
                    kmz_plancha.colores_desde_imagen(ruta, c["objetos"], self.area)
                except Exception as e:
                    self.errores.append(f"Plancha {n}: los colores de las unidades no se pudieron tomar "
                                        f"de la imagen del KMZ ({e})")
            if "unidad" in kmz_plancha.tabla(c["nombre"]) and (kmz_plancha.colores_sin_uso(c["objetos"])
                                                                or kmz_plancha.colores_grises(c["objetos"])):
                dudosas.add(n)          # ni el KMZ ni su imagen traen los colores (194, 212, 213)
            kmz_plancha.marcar_unidades(c["objetos"])
        if c["tipo"] == "punto":
            if n not in self.rumbos_gdb and "estructural" in kmz_plancha.tabla(c["nombre"]) and \
                    not any(str(a.get("Rumbo") or "").strip() for _, a, _ in c["objetos"]):
                try:
                    self._rumbos_e00(n, c)      # sin geodatabase (la 280): la cobertura vieja dms_t.e00
                except Exception as e:          # es un dato de más: sin él, el rumbo sale del ícono
                    QgsMessageLog.logMessage(f"Plancha {n}: rumbos del E00 sin leer ({e})", "Insumos geo")
            self._completar_rumbos(n, c)    # rumbo y buzamiento de la geodatabase vieja, si al KMZ le faltan
            if "estructural" in kmz_plancha.tabla(c["nombre"]):
                self._rumbo_desde_icono(c)  # lo que siga sin rumbo: del ángulo del ícono (sin buzamiento)
            if kmz_plancha.parte(c["nombre"]) == "estructural":
                self._giro_del_mapa(c)      # hacia dónde lo dibujó el SGC, para girar el símbolo igual
        hrefs = {a["__icono"] for _, a, _ in c["objetos"] if a.get("__icono")}
        if c["tipo"] == "punto" and hrefs:
            # el ícono del SGC de cada punto (ya girado): algunas planchas, como la 97, no traen rumbo
            # ni buzamiento en los atributos y la orientación solo está en el ícono
            try:
                rutas = kmz_plancha.iconos_a_carpeta(ruta, hrefs, os.path.join(carpeta, f"plancha_{n}_iconos"))
            except Exception:
                rutas = {}
            for _, a, _ in c["objetos"]:
                a["icono_sgc"] = rutas.get(a.get("__icono"), "")
            if "icono_sgc" not in c["campos"]:
                c["campos"].append("icono_sgc")
        # la clave sin mayúsculas ni tildes: el SGC escribe «Unidades geológicas» en unas planchas y
        # «Unidades Geológicas» en otras, y las dos van a la misma tabla del GeoPackage
        j = juntas.setdefault((kmz_plancha.tabla(c["nombre"]), c["tipo"]),
                              dict(nombre=c["nombre"], tipo=c["tipo"], campos=[], objetos=[]))
        j["campos"] += [k for k in c["campos"] if k not in j["campos"]]
        j["objetos"] += [(n, g, atr, color) for g, atr, color in c["objetos"]]

    def _kmz(self, capas, a_salida, da):
        """Mapa editable de las planchas del área: baja el KMZ (o la geodatabase) de cada plancha y guarda cada
        capa como tabla del GeoPackage, recortada al área, con el número de plancha. 'capas': las entradas del
        catálogo marcadas, cada una con su «parte»: «geologia» (unidades, contactos…) o «estructural» (fallas,
        pliegues, datos estructurales…). Solo se escriben las capas de las partes marcadas."""
        from . import codigos, kmz_plancha, unidades
        por_parte = {c.get("parte", "geologia"): c for c in capas}
        capa = capas[0]
        objs = self._bajar_objetos(capa["url"], definicion(capa))
        if not objs:
            raise RuntimeError("no hay planchas 1:100.000 en esta área")
        carpeta = os.path.splitext(self.ruta)[0] + "_planchas_kmz"
        os.makedirs(carpeta, exist_ok=True)
        juntas, sin_kmz, con_gdb, sin_mapa = {}, [], [], []
        dudosas, marcos = set(), {}       # planchas sin los colores verdaderos de las unidades; su contorno
        for i, o in enumerate(sorted(objs, key=lambda o: str((o.get("properties") or {}).get("ECG_NUMR_P"))), 1):
            if self.isCanceled():
                return
            p = o.get("properties") or {}
            n = _numero(p.get("ECG_NUMR_P"))
            self._va_en(n, i, len(objs))
            if str(p.get("ECG_VECTOR") or "").strip() == "SinCartografiaGeologica" or \
                    str(p.get("ECG_SIMBL") or "").strip().lower().startswith("sin cartograf"):
                sin_mapa.append(n)          # p. ej. la 462 (Mitú): el SGC nunca hizo ese mapa; no hay nada que bajar
                continue
            marcos[n] = (p, o.get("geometry"))
            ruta = os.path.join(carpeta, f"plancha_{n}.kmz")
            # primero la geodatabase original del mapa: trae nombre, edad y descripción de las unidades y el
            # nombre de las fallas; el KMZ solo los códigos. Si no trae unidades, se usa el KMZ.
            if kmz_plancha.indice(n).get("gdb") and self._gdb(n, juntas, exigir_unidades=True):
                con_gdb.append(n)
                dudosas.add(n)              # la geodatabase no guarda colores
                continue
            if self.isCanceled():
                return
            if not (os.path.exists(ruta) and os.path.getsize(ruta) > 1000):
                # enlace real según el inventario del SGC; si no está, el nombre de siempre
                url = kmz_plancha.indice(n).get("kmz") or kmz_plancha.url_kmz(p.get("ECG_URL_PL"), n)
                datos = kmz_plancha.bajar(url, self.isCanceled) if url else None
                if datos is None:
                    # sin KMZ: la geodatabase aunque no traiga unidades, si el SGC la entrega; si no, el PDF
                    if kmz_plancha.indice(n).get("gdb") and self._gdb(n, juntas):
                        con_gdb.append(n)
                        dudosas.add(n)
                        continue
                    sin_kmz.append(n)
                    self._pdf_en_lugar_de_kmz(n, p, o.get("geometry"))
                    continue
                with open(ruta, "wb") as fh:
                    fh.write(datos)
            try:
                capas_kmz = kmz_plancha.leer(ruta)
            except Exception as e:
                self.errores.append(f"Mapa editable de la plancha {n}: el KMZ no se pudo leer ({e})")
                continue
            try:                    # el dibujo oficial (triángulos, flechas…) que el KMZ trae como imagen
                self.kmz_dibujo += [(n, nom, tif, por_parte[kmz_plancha.parte(nom)]["clave"]) for nom, tif in
                                    kmz_plancha.dibujo_sgc(ruta, self.area, carpeta, n, partes=tuple(por_parte))]
            except Exception as e:
                self.errores.append(f"Dibujo del SGC de la plancha {n}: no se pudo sacar del KMZ ({e})")
            for c in capas_kmz:
                try:
                    self._capa_kmz(n, ruta, carpeta, c, por_parte, juntas, dudosas)
                except Exception as e:      # una capa dañada no debe dejar sin mapa a las demás planchas
                    self.errores.append(f"Plancha {n}, {c['nombre']}: no se pudo procesar ({e})")
        self.planchas_gdb = con_gdb
        self._plancha = ""
        self.paso.emit("Armando las capas y sus colores…")
        if dudosas and "geologia" in por_parte:
            self._colores_desde_pdf(juntas, dudosas, marcos)
        if sin_mapa:
            self.avisos.append(f"La plancha {', '.join(sin_mapa)} no tiene cartografía geológica: el SGC aún no ha "
                                f"hecho ese mapa 1:100.000, así que esa parte del área queda vacía. Para verla, "
                                f"marque el Atlas Geológico 1:500.000 o la geología 2023")
        con_pdf = [n for n in sin_kmz if any(k == n for k, _ in self.planchas)]
        if con_pdf:
            self.avisos.append(f"Mapa editable: la plancha {', '.join(con_pdf)} no tiene editable (KMZ ni "
                                f"geodatabase) que el SGC entregue; en su lugar quedó su mapa en PDF, como imagen. Para tener capas "
                                f"editables ahí, marque la geología 2023 o el Atlas Geológico 1:500.000")
        if not juntas:
            if sin_kmz or sin_mapa:
                return                            # solo hubo planchas sin KMZ (quedaron sus PDF) o sin mapa
            raise RuntimeError("ninguna plancha del área tiene mapa editable (KMZ) publicado")
        orden = {"poligono": 0, "linea": 1, "punto": 2}
        for j in sorted(juntas.values(), key=lambda j: orden[j["tipo"]]):
            if self.isCanceled():
                return
            parte = kmz_plancha.parte(j["nombre"])
            if parte not in por_parte:
                continue
            capa = por_parte[parte]
            tipo = j["tipo"]
            wkb = {"poligono": "MultiPolygon", "linea": "MultiLineString", "punto": "MultiPoint"}[tipo]
            medida = {"poligono": "AREA_HA", "linea": "LONG_KM"}.get(tipo)
            _unir_campos_por_mayusculas(j)       # «NMG» de una plancha y «nmg» de otra: el GeoPackage no los separa
            numericos = [k for k in j["campos"] if k.lower() not in ("código", "codigo")      # códigos: texto
                         and all(kmz_plancha.es_numero(a[k]) for _, _, a, _ in j["objetos"] if a.get(k, "") != "")
                         and any(a.get(k, "") != "" for _, _, a, _ in j["objetos"])]
            # «Clase»: lo que significa el código (Falla de rumbo dextral cubierta, Capa inclinada…), según el
            # diccionario de datos del SGC (codigos.py); la geodatabase a veces ya lo trae de sus dominios
            cod = codigos.campo_codigo(j["campos"]) if tipo != "poligono" else None
            # unidades: símbolo, nombre y edad en campos fijos, aunque cada plancha los traiga con otro nombre
            ug = tipo == "poligono" and any("__simbolo" in a for _, _, a, _ in j["objetos"])
            campos_ug = ["Símbolo", "Nombre de la unidad", "Edad", "Descripción", "Origen del nombre"] if ug else []
            # sin los que chocarían (sin distinguir mayúsculas) con los campos fijos que se agregan aquí
            fijos = {"plancha", "color_sgc", (medida or "").lower()} | {k.lower() for k in campos_ug} | \
                ({"clase"} if cod else set())
            # sin las columnas que el SGC dejó vacías en todos los objetos (en las estaciones geológicas: litología,
            # muestra, UG observada, comentarios…): solo confundían, parecía que el plugin perdía los datos
            campos = [k for k in j["campos"] if k.lower() not in fijos
                      and any(str(a.get(k, "")).strip() not in ("", "None") for _, _, a, _ in j["objetos"])]
            sal = QgsVectorLayer(wkb, j["nombre"], "memory")
            sal.setCrs(self.crs)
            sal.dataProvider().addAttributes(
                [QgsField("Plancha", _TEXTO)] + ([QgsField("Clase", _TEXTO)] if cod else [])
                + [QgsField(k, _TEXTO) for k in campos_ug]
                + [QgsField(k, _DOUBLE if k in numericos else _TEXTO) for k in campos]
                + [QgsField("color_sgc", _TEXTO)] + ([QgsField(medida, _DOUBLE)] if medida else []))
            sal.updateFields()
            nuevas = []
            for n, g, atr, color in j["objetos"]:
                if not g.intersects(self.area):
                    continue
                if tipo != "punto":
                    g = _partes_del_tipo(g.intersection(self.area), tipo)
                    if g is None:
                        continue
                valores = [n]
                if cod:
                    valores.append(codigos.describir(atr.get(cod, ""), j["nombre"], tipo) or atr.get("Clase", "")
                                   or f"{j['nombre']}: código fuera del diccionario del SGC")
                if ug:
                    s = atr.get("__simbolo", "")
                    nombre, edad, origen = atr.get("__nombre", ""), atr.get("__edad", ""), ""
                    desc = atr.get("Descripción", "") or atr.get("Descripcion", "")
                    nombre2, edad2, origen2, desc2 = unidades.buscar(s, n)
                    if nombre:
                        origen = "SGC, misma plancha"
                    else:
                        nombre, origen = nombre2, origen2
                    edad, desc = edad or edad2, desc or desc2
                    if not edad and unidades.edad_por_simbolo(s):
                        edad = unidades.edad_por_simbolo(s) + " (según el símbolo)"
                    valores += [s, nombre, edad, desc, origen]
                for k in campos:
                    v = atr.get(k, "")
                    valores.append((float(v.replace(",", ".")) if v != "" else None) if k in numericos else v)
                valores.append(color)
                if medida == "AREA_HA":
                    valores.append(round(da.measureArea(g) / 1e4, 4))
                elif medida == "LONG_KM":
                    valores.append(round(da.measureLength(g) / 1e3, 4))
                g = QgsGeometry(g)
                g.transform(a_salida)
                g.convertToMultiType()
                nf = QgsFeature(sal.fields())
                nf.setGeometry(g)
                nf.setAttributes(valores)
                nuevas.append(nf)
            if not nuevas:
                continue
            sal.dataProvider().addFeatures(nuevas)
            nombre_tabla = f"{capa['clave']}__{kmz_plancha.tabla(j['nombre'])}"
            if sum(1 for x in juntas.values()
                   if kmz_plancha.tabla(x["nombre"]) == kmz_plancha.tabla(j["nombre"])) > 1:   # mismo nombre, otra geometría
                nombre_tabla += "_" + tipo
            self._escribir(sal, nombre_tabla, False)
            self.kmz.append((nombre_tabla, j["nombre"], tipo, len(nuevas), capa["clave"]))
        if not self.kmz and not sin_kmz:
            if set(por_parte) == {"estructural"}:
                raise RuntimeError("ninguna falla, pliegue, lineamiento ni dato estructural de las planchas cae "
                                   "dentro del área")
            raise RuntimeError("las planchas tienen mapa editable, pero nada de él cae dentro del área")

    def _colores_desde_pdf(self, juntas, dudosas, marcos):
        """Colores originales de las unidades tomados del mapa en PDF de la plancha (el que publica el SGC), para las
        planchas cuyo editable no los trae: geodatabase (no guarda colores) o KMZ transparente con la imagen en
        grises. El PDF se baja solo para esto si no se pidió: no se carga como capa."""
        from . import kmz_plancha
        unidades = [j for (t, tipo), j in juntas.items() if tipo == "poligono" and "unidad" in t and "geomorf" not in t]
        for n in sorted(dudosas, key=lambda x: int(x) if str(x).isdigit() else 0):
            if self.isCanceled():
                return
            sitios = [(j, i) for j in unidades for i, o in enumerate(j["objetos"]) if o[0] == n]
            if not sitios:
                continue
            tif = next((t for k, t in self.planchas if k == n), None)
            if tif is None:
                n_pl, n_pdf, n_err, n_av = len(self.planchas), len(self.pdfs), len(self.errores), len(self.avisos)
                p, geom = marcos.get(n, ({}, None))
                if not self._pdf_georref_sgc(n) and geom:
                    self._pdf_en_lugar_de_kmz(n, p, geom)
                tif = next((t for k, t in self.planchas[n_pl:] if k == n), None)
                # no se pidió el PDF: ni la imagen ni sus mensajes
                del self.planchas[n_pl:], self.pdfs[n_pdf:], self.errores[n_err:], self.avisos[n_av:]
            if not tif:
                self.errores.append(f"Plancha {n}: su mapa en PDF no se pudo bajar; las unidades quedan con colores "
                                    f"aproximados (los más usados por el SGC para cada símbolo)")
                continue
            objetos = [j["objetos"][i][1:] for j, i in sitios]
            try:
                kmz_plancha.colores_desde_tif(tif, objetos, self.area)
            except Exception as e:
                self.errores.append(f"Plancha {n}: los colores no se pudieron tomar de su mapa en PDF ({e})")
                continue
            for (j, i), (g, a, c) in zip(sitios, objetos):
                j["objetos"][i] = (n, g, a, c)

    def _gdb(self, n, juntas, exigir_unidades=False):
        """Agrega a 'juntas' las capas de la geodatabase del mapa de la plancha.
        True si se pudo; False si no hay, el SGC no la entrega o (con exigir_unidades) no trae unidades
        geológicas, y entonces no agrega nada."""
        from urllib.parse import quote
        from qgis.core import QgsCoordinateReferenceSystem
        from . import gdb_plancha, kmz_plancha, unidades
        ruta = kmz_plancha.indice(n).get("gdb")
        if not ruta:
            return False
        carpeta = os.path.join(os.path.splitext(self.ruta)[0] + "_planchas_gdb", ruta.rsplit("/", 1)[1])

        def bajar_archivo(r):
            estado, datos = pedir("https://recordcenter.sgc.gov.co" + quote(r), self.isCanceled)
            return datos if estado == 200 else None

        try:
            capas = gdb_plancha.bajar(ruta, carpeta, bajar_archivo, self.isCanceled)
            datos = gdb_plancha.leer(carpeta, capas)
        except Exception as e:
            if not exigir_unidades:                     # si no, queda el KMZ y no hace falta avisar
                self.errores.append(f"Mapa editable de la plancha {n}: la geodatabase no se pudo usar ({e})")
            return False
        if not datos:
            return False
        # solo vale más que el KMZ la del modelo nuevo, con el nombre de las unidades; la vieja (ucg_p, fge_l…)
        # trae solo el símbolo y le faltan los contactos que el KMZ sí tiene
        if exigir_unidades and not any(c["tipo"] == "poligono" and c["nombre"] == "Unidades geológicas"
                                       and "Nombre UG" in c["campos"] for c in datos):
            # pero su dms_t_point sí trae RUM y BUZ, que al KMZ de muchas planchas les faltan (386, 111, 147…):
            # se guardan para completar los puntos del KMZ (Rumbo del KMZ = RUM, comprobado en la 364 y la 75)
            self._rumbos_gdb_vieja(n, datos)
            return False
        for c in datos:
            gdb_plancha.poner_giro(n, c)        # «Azimut» es el rumbo en unas planchas y el buzamiento en otras
            srs = QgsCoordinateReferenceSystem.fromWkt(c["srs_wkt"]) if c["srs_wkt"] else QgsCoordinateReferenceSystem()
            a4686 = QgsCoordinateTransform(srs, SRC, QgsProject.instance()) if srs.isValid() else None
            # en el modelo viejo SIMBOLO es un número y el símbolo va en COD o NMG
            # (solo un campo con valores: la 212 trae «SIMBOLO» vacío y el símbolo en «Nombre UG»)
            simbolo = next((k for k in ("Símbolo UG", "Símbolo UGM", "COD", "NMG", "Cod", "SIMBOLO")
                            if k in c["campos"] and any(str(a.get(k) or "").strip() for _, a in c["objetos"])), None)
            nombre_ug = next((k for k in ("Nombre UG", "Nombre UGM") if k in c["campos"]), None)
            if simbolo is None and c["tipo"] == "poligono" and nombre_ug and all(
                    len(str(a.get(nombre_ug) or "").strip()) <= 12 and " " not in str(a.get(nombre_ug) or "").strip()
                    for _, a in c["objetos"]):
                simbolo, nombre_ug = nombre_ug, None    # la 212 guarda el símbolo («Qtp») en «Nombre UG»
            j = juntas.setdefault((kmz_plancha.tabla(c["nombre"]), c["tipo"]),
                                  dict(nombre=c["nombre"], tipo=c["tipo"], campos=[], objetos=[]))
            j["campos"] += [k for k in c["campos"] if k not in j["campos"]]
            for wkb, atr in c["objetos"]:
                g = QgsGeometry()
                g.fromWkb(wkb)
                if g.isEmpty():
                    continue
                if a4686:
                    g.transform(a4686)
                atr = {k: (v if isinstance(v, str) else str(v)) for k, v in atr.items()}
                if c["tipo"] == "poligono" and simbolo:
                    s = atr.get(simbolo, "").strip()
                    atr["__simbolo"] = s
                    if nombre_ug and atr.get(nombre_ug):
                        atr["__nombre"] = atr[nombre_ug]
                    if atr.get("Edad"):
                        atr["__edad"] = atr["Edad"]
                    # la geodatabase no guarda colores: los del KMZ de la misma plancha, o los más usados
                    color = unidades.color(s, n) or gdb_plancha.color_unidad(s)
                else:
                    color = "#000000" if c["tipo"] == "linea" else None
                j["objetos"].append((n, g, atr, color))
        return True

    def _rumbos_gdb_vieja(self, n, datos):
        """Guarda en self.rumbos_gdb[n] {(lon, lat) redondeados a 1e-4°: [(lon, lat, rumbo, buzamiento)]} con los
        datos estructurales (dms_t_point: COD, RUM, BUZ) de la geodatabase vieja de la plancha."""
        from qgis.core import QgsCoordinateReferenceSystem
        for c in datos:
            if c["tipo"] != "punto" or "RUM" not in c["campos"]:
                continue
            srs = QgsCoordinateReferenceSystem.fromWkt(c["srs_wkt"]) if c["srs_wkt"] else QgsCoordinateReferenceSystem()
            a4686 = QgsCoordinateTransform(srs, SRC, QgsProject.instance()) if srs.isValid() else None
            celdas = self.rumbos_gdb.setdefault(n, {})
            for wkb, atr in c["objetos"]:
                rum = atr.get("RUM")
                if rum in (None, ""):
                    continue
                g = QgsGeometry()
                g.fromWkb(wkb)
                if g.isEmpty():
                    continue
                if a4686:
                    g.transform(a4686)
                p = g.asPoint() if not g.isMultipart() else g.asMultiPoint()[0]
                celdas.setdefault((round(p.x(), 4), round(p.y(), 4)), []).append(
                    (p.x(), p.y(), rum, atr.get("BUZ")))

    # Zonas del datum Bogotá (elipsoide Internacional 1909): las coberturas E00 del SGC traen la proyección sin
    # el datum, y sin él los puntos quedan corridos cientos de metros. Se reconoce la zona por el meridiano central.
    _ZONAS_BOGOTA = {-77.0809: 21896, -74.0809: 21897, -71.0809: 21898, -68.0809: 21899}

    def _rumbos_e00(self, n, c):
        """Para planchas sin geodatabase: baja las coberturas ArcInfo dms_t.e00 que el índice da para la plancha
        (punto con COD, RUM y BUZ, como el dms_t_point de las geodatabases viejas) y guarda en self.rumbos_gdb[n]
        la primera cuyos puntos caen sobre los del KMZ (al menos la mitad a menos de 15 m)."""
        from urllib.parse import quote
        from osgeo import ogr, osr
        from qgis.core import QgsCoordinateReferenceSystem
        from . import e00, kmz_plancha
        rutas = kmz_plancha.indice(n).get("e00") or []
        carpeta = os.path.splitext(self.ruta)[0] + "_planchas_e00"
        for i, r in enumerate(rutas):
            if self.isCanceled():
                return
            estado, datos = pedir("https://recordcenter.sgc.gov.co" + quote(r), self.isCanceled)
            if estado != 200:
                continue
            os.makedirs(carpeta, exist_ok=True)
            archivo = os.path.join(carpeta, f"plancha_{n}_dms_t_{i}.e00")
            try:                        # la de la 205 viene comprimida y GDAL así no la lee
                if e00.comprimido(datos):
                    datos = e00.descomprimir(datos)
                datos = e00.marcar_vacios(datos, ("RUM", "BUZ"))
                with open(archivo, "wb") as fh:
                    fh.write(datos)
                ds = ogr.Open(archivo)
            except Exception as e:      # cobertura dañada: se prueba la siguiente; el mapa sigue sin ella
                ds = None
                QgsMessageLog.logMessage(f"Plancha {n}: no se pudo leer {r} ({e})", "Insumos geo")
            capa = ds.GetLayerByName("LAB") if ds else None
            if capa is None or capa.GetLayerDefn().GetFieldIndex("RUM") < 0:
                continue
            srs = capa.GetSpatialRef()
            crs = QgsCoordinateReferenceSystem()
            if srs is not None:
                p4 = srs.ExportToProj4()
                if "+proj=tmerc" in p4 and "+ellps=intl" in p4 and "+towgs84" not in p4:
                    lon0 = srs.GetProjParm(osr.SRS_PP_CENTRAL_MERIDIAN)
                    epsg = next((e for m, e in self._ZONAS_BOGOTA.items() if abs(m - lon0) < 0.01), None)
                    if epsg:
                        crs = QgsCoordinateReferenceSystem(f"EPSG:{epsg}")
                if not crs.isValid():
                    crs = QgsCoordinateReferenceSystem.fromWkt(srs.ExportToWkt())
            if not crs.isValid():
                continue
            a4686 = QgsCoordinateTransform(crs, SRC, QgsProject.instance())
            celdas = {}
            for f in capa:
                rum, buz, g = f["RUM"], f["BUZ"], f.GetGeometryRef()
                if str(buz).strip() == str(e00.VACIO):          # el SGC no lo escribió: no es una capa horizontal
                    buz = None
                if rum in (None, "") or str(rum).strip() == str(e00.VACIO) or g is None:
                    continue
                p = a4686.transform(QgsPointXY(g.GetX(), g.GetY()))
                celdas.setdefault((round(p.x(), 4), round(p.y(), 4)), []).append(
                    (p.x(), p.y(), rum, buz))
            ds = None
            celdas = self._sin_corrimiento(celdas, c["objetos"])
            cerca = sum(1 for g, _, _ in c["objetos"] if self._mas_cercano(celdas, g) is not None)
            if celdas and cerca >= 0.5 * len(c["objetos"]):
                self.rumbos_gdb[n] = celdas
                return

    def _sin_corrimiento(self, celdas, objetos):
        """Las mismas celdas llevadas sobre los puntos del KMZ. La cobertura puede caer toda corrida unos metros por
        el cambio de datum: la de la 205 queda a 16 m, siempre hacia el mismo lado, y con 15 m de tolerancia no
        coincidía ningún punto. Se mide el corrimiento más común (hasta 22 m) y se descuenta solo si casi todos
        los puntos tienen el mismo; si no, se devuelven como estaban."""
        from statistics import median
        dif = []
        for g, _, _ in objetos:
            q = self._mas_cercano(celdas, g, 22.0)
            if q is not None:
                p = g.asPoint() if not g.isMultipart() else g.asMultiPoint()[0]
                dif.append((p.x() - q[0], p.y() - q[1]))
        if len(dif) < max(3, 0.5 * len(objetos)):
            return celdas
        dx, dy = median(d[0] for d in dif), median(d[1] for d in dif)
        iguales = sum(1 for d in dif if abs(d[0] - dx) < 2e-5 and abs(d[1] - dy) < 2e-5)        # unos 2 m
        if iguales < 0.8 * len(dif):
            return celdas
        nuevas = {}
        for q in (q for lista in celdas.values() for q in lista):
            x, y = q[0] + dx, q[1] + dy
            nuevas.setdefault((round(x, 4), round(y, 4)), []).append((x, y) + tuple(q[2:]))
        return nuevas

    @staticmethod
    def _rumbo_desde_icono(c):
        """ArcGIS exporta al KMZ un ícono PNG por cada ángulo del dato estructural y lo nombra
        «Layer0_Symbol_<id>_<ángulo>.png», con ángulo = 360 − RUM (comprobado en los 79 puntos de la 280 contra
        su cobertura E00). A los puntos sin rumbo se les pone Rumbo = (360 − ángulo) % 360, sin buzamiento: el
        KMZ no lo trae y las geodatabases de esas planchas (.mdb) el SGC no las deja bajar (411). Solo si los
        ángulos varían: si todos son 0, los íconos no estaban girados y no dicen nada."""
        import re
        angulos = {}
        for i, (_, atr, _) in enumerate(c["objetos"]):
            if str(atr.get("Rumbo") or "").strip():
                continue
            m = re.search(r"_Symbol_[0-9A-Fa-f]+_(\d+)\.png$", atr.get("__icono") or "")
            if m:
                angulos[i] = int(m.group(1))
        if len(set(angulos.values())) < 2:
            return 0
        for i, ang in angulos.items():
            atr = c["objetos"][i][1]
            atr["Rumbo"] = str((360 - ang) % 360)
            atr.setdefault("Buzamiento", "")
        c["campos"] += [k for k in ("Rumbo", "Buzamiento") if k not in c["campos"]]
        return len(angulos)

    @staticmethod
    def _giro_del_mapa(c):
        """giro_sgc: dirección del buzamiento con que el SGC dibujó cada dato, según el ángulo de su ícono en el
        KMZ. Hace falta porque la columna «Rumbo» no significa lo mismo en todas las planchas: casi siempre es la
        dirección del buzamiento, pero en las 2 a 6, 10, 10BIS, 72, 98 y 99 el ícono sale 90° más allá, y en la 210
        la mitad sale al contrario (revisados los 333 KMZ el 26-dic-2026). La posición de base del ícono
        depende del código: diente al norte en los viejos (6 dígitos), al sur en 400000 y al este en los nuevos
        (06.02…). Los códigos con base que cambia de una plancha a otra se dejan con su Rumbo o Azimut."""
        import re

        from . import codigos
        campo = codigos.campo_codigo(c["campos"])
        if campo is None:
            return 0
        giros, angulos = {}, set()
        for i, (_, atr, _) in enumerate(c["objetos"]):
            m = re.search(r"_Symbol_[0-9A-Fa-f]+_(\d+)\.png$", atr.get("__icono") or "")
            cod = re.sub(r"\.0$", "", str(atr.get(campo) or "").strip())
            if not m:
                continue
            ang = int(m.group(1))
            if re.fullmatch(r"\d{6}", cod):
                if cod in ("400300", "410100", "420100", "430100"):
                    continue
                base = 180 if cod == "400000" else 0
            elif re.match(r"0[1-7]\.\d", cod) and cod != "06.19":
                base = 90
            elif cod.startswith("08."):
                base = 0
            else:
                continue
            angulos.add(ang % 360)
            giros[i] = (base - ang) % 360
        if len(angulos) < 3:          # íconos sin girar (la 61): no dicen nada
            return 0
        for i, g in giros.items():
            c["objetos"][i][1]["giro_sgc"] = str(g)
        if "giro_sgc" not in c["campos"]:
            c["campos"].append("giro_sgc")
        return len(giros)

    @staticmethod
    def _mas_cercano(celdas, g, tolerancia=15.0):
        """(lon, lat, rumbo, buzamiento) de 'celdas' más cercano al punto g, si está a menos de 'tolerancia' m."""
        p = g.asPoint() if not g.isMultipart() else g.asMultiPoint()[0]
        cx, cy = round(p.x(), 4), round(p.y(), 4)
        cerca = [q for dx in (-2e-4, -1e-4, 0, 1e-4, 2e-4) for dy in (-2e-4, -1e-4, 0, 1e-4, 2e-4)
                 for q in celdas.get((round(cx + dx, 4), round(cy + dy, 4)), [])]
        if not cerca:
            return None
        q = min(cerca, key=lambda q: (q[0] - p.x()) ** 2 + (q[1] - p.y()) ** 2)
        if (q[0] - p.x()) ** 2 + (q[1] - p.y()) ** 2 > (tolerancia / 111000.0) ** 2:
            return None
        return q

    def _completar_rumbos(self, n, c):
        """Pone Rumbo y Buzamiento a los puntos del KMZ que no los traen, desde la geodatabase vieja de la plancha
        o su cobertura dms_t.e00 (mismo sitio, a menos de 15 m: la E00 de la 280 queda a 4-6 m del KMZ).
        Sin ellos solo se dibuja el ícono pequeño del SGC."""
        celdas = self.rumbos_gdb.get(n)
        if not celdas or c["tipo"] != "punto" or \
                any(str(a.get("Rumbo") or "").strip() for _, a, _ in c["objetos"]):
            return 0
        puestos = 0
        for g, atr, _ in c["objetos"]:
            q = self._mas_cercano(celdas, g)
            if q is None:
                continue
            _, _, rum, buz = q
            atr["Rumbo"] = str(rum)
            atr["Buzamiento"] = "" if buz in (None, "") else str(buz)
            puestos += 1
        if puestos:
            c["campos"] += [k for k in ("Rumbo", "Buzamiento") if k not in c["campos"]]
        return puestos

    def _bajar_pdf(self, url, ruta):
        import shutil
        if os.path.exists(ruta) and os.path.getsize(ruta) > 1000:
            return True
        # La copia lleva el nombre del archivo del SGC: si el índice cambia de PDF (la 10 tenía el de la 10 BIS),
        # no se reusa el viejo guardado con el mismo número de plancha.
        import re
        origen = re.sub(r"[^\w.-]", "_", url.strip().rsplit("/", 1)[-1])
        copia = (os.path.join(self.cache_pdf, os.path.basename(ruta)[:-4] + "__" + origen)
                 if self.cache_pdf else None)
        if copia and os.path.exists(copia) and os.path.getsize(copia) > 1000:
            shutil.copyfile(copia, ruta)          # ya se bajó en una vista anterior
            return True
        self._haciendo("bajando el mapa en PDF (puede pesar hasta 50 MB)…")
        _, datos = pedir(url.strip().replace("http://", "https://", 1), self.isCanceled)
        if not datos.startswith(b"%PDF"):
            return False
        with open(ruta, "wb") as fh:
            fh.write(datos)
        if copia:
            try:
                os.makedirs(self.cache_pdf, exist_ok=True)
                shutil.copyfile(ruta, copia)
            except OSError:
                pass
        return True

    def _pdf_georref_sgc(self, n):
        """Pone en el mapa el PDF que el SGC publica ya georreferenciado (Origen Nacional), si existe.
        True si quedó; False si no hay o falló (entonces se usa el escaneado con nuestro método)."""
        from . import kmz_plancha
        if any(k == n for k, _ in self.planchas):
            return True
        url = kmz_plancha.indice(n).get("pdf_georref")
        if not url:
            return False
        carpeta = os.path.splitext(self.ruta)[0] + "_planchas_pdf"
        os.makedirs(carpeta, exist_ok=True)
        pdf = os.path.join(carpeta, f"plancha_{n}_mapa_georref_sgc.pdf")
        try:
            if not self._bajar_pdf(url, pdf):
                return False
            tif = pdf[:-4] + ".tif"
            if os.path.exists(tif + ".ubicacion_original.json"):     # un ajuste con puntos anterior ya no aplica
                os.remove(tif + ".ubicacion_original.json")
            self._haciendo("convirtiendo el PDF en imagen…")
            kmz_plancha.pdf_georref_a_tif(pdf, tif)
        except Exception:
            return False
        self.pdfs.append(pdf)
        self.planchas.append((n, tif))
        return True

    def _pdf_en_lugar_de_kmz(self, n, props, geojson):
        """Plancha sin editable: su mapa en PDF como imagen en su sitio. Primero el PDF que el SGC ya publica
        georreferenciado (Origen Nacional); si no hay, el PDF escaneado puesto en su sitio con nuestro método."""
        from . import kmz_plancha
        if any(k == n for k, _ in self.planchas):
            return                                         # ya la puso la opción de planchas con PDF
        if self._pdf_georref_sgc(n):
            return
        carpeta = os.path.splitext(self.ruta)[0] + "_planchas_pdf"
        os.makedirs(carpeta, exist_ok=True)
        url = str(props.get("ECG_URL_PL") or "").strip()
        if not url.startswith("http"):
            self.avisos.append(f"Plancha {n}: el SGC no publica ni editable ni PDF del mapa")
            return
        pdf = os.path.join(carpeta, f"plancha_{n}_mapa.pdf")
        if not self._bajar_pdf(url, pdf):
            self.errores.append(f"Plancha {n}: el PDF del mapa no se pudo bajar (el servidor del SGC no lo entregó tras varios "
                                "intentos; pruebe más tarde)")
            return
        self.pdfs.append(pdf)
        try:
            from osgeo import ogr
            self._marcos[n] = QgsGeometry.fromWkt(ogr.CreateGeometryFromJson(json.dumps(geojson)).ExportToWkt())
        except Exception:
            self.errores.append(f"Plancha {n}: el PDF se guardó, pero sin el contorno no se pudo poner en el mapa")
            return
        self._poner_en_sitio(n, pdf)

    def _poner_en_sitio(self, n, pdf):
        """El mapa en PDF de la plancha, como GeoTIFF ubicado en sus coordenadas (para verlo en QGIS)."""
        from .georref_plancha import georreferenciar
        tif = pdf[:-4] + ".tif"
        if os.path.exists(tif + ".ubicacion_original.json"):     # un ajuste con puntos anterior ya no aplica
            os.remove(tif + ".ubicacion_original.json")
        try:
            self._haciendo("poniendo el PDF en su sitio (hasta un minuto)…")
            _, aviso = georreferenciar(pdf, self._marcos[n], tif)
            self.planchas.append((n, tif))
            if aviso:
                self.avisos.append(f"Plancha {n}: {aviso}")
        except Exception as e:
            self.errores.append(f"Plancha {n}: el PDF se guardó, pero no se pudo poner en el mapa ({e})")

    def finished(self, ok):
        if self.al_terminar:
            self.al_terminar(ok, self)


def metadatos(capa, n, texto_area):
    m = QgsLayerMetadata()
    m.setTitle(capa["nombre"])
    m.setAbstract(f"{capa['nombre']}.\n{n} objetos recortados a {texto_area}.\nAREA_HA y LONG_KM son medidas "
                  f"elipsoidales (GRS80) tras el recorte.\nFuente: {capa['url']}\n"
                  f"Descargado el {datetime.date.today().isoformat()} con el aplicativo Insumos geo Colombia.")
    m.setKeywords({"tema": ["Colombia", "insumos", capa["clave"]]})
    m.setRights(["Revise las condiciones de uso de la entidad que publica el servicio."])
    return m
