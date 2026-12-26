"""Mapa editable de una plancha en geodatabase de ArcGIS (FileGDB) publicada por el SGC en recordcenter.

Algunas planchas no tienen KMZ pero sí la geodatabase original del mapa (mg122_ON.gdb, Gl_Pl_219_ON.gdb…).
El servidor no deja leer por partes ni listar por HTTP, así que se bajan solo los archivos necesarios:
  1. las tablas del sistema (catálogo a00000001 y GDB_Items a00000004, que dice en qué grupo va cada capa);
  2. las tablas de las capas de geología (sin índices: GDAL las lee igual).
Así una geodatabase de 1.800 archivos se reduce a unos 40 (≈5 MB).

Dos familias de geodatabases del SGC:
  - modelo nuevo: grupo «Geologia» (UG, Contactos, Fallas, Pliegues, Estratificacion, Foliaciones…), a veces
    también «Geomorfologia»;
  - modelo viejo (tipo cobertura de ArcInfo): grupos ucg_p (unidades), cor_l, fge_l (fallas), pli_l (pliegues),
    dms_t, lmt_l, rno_l… La leyenda (ley_*) no se usa."""
import os
import re

from osgeo import gdal, ogr

BASE = ["gdb", "timestamps"] + [f"a{k:08x}.{e}" for k in range(1, 10) for e in ("gdbtable", "gdbtablx")]
GRUPOS_NUEVOS = ("geologia", "geomorfologia")
NO_VIEJOS = ("ley_",)                     # leyenda del modelo viejo
NOMBRES_VIEJOS = {"ucg": "Unidades geológicas", "fge": "Fallas", "pli": "Pliegues",
                  "dms": "Datos estructurales"}
GEOM_VIEJOS = {"ucg": "polygon", "fge": "arc", "pli": "arc", "dms": "point"}
NOMBRES_NUEVOS = {"ug": "Unidades geológicas", "estratificacion": "Estratificación",
                  "elemecartopaleontológicos": "Elementos paleontológicos", "zonasfalla": "Zonas de falla",
                  "datacionesradiometricas": "Dataciones radiométricas", "mineriapunto": "Minería (puntos)",
                  "mineriapol": "Minería (polígonos)", "minerialinea": "Minería (líneas)",
                  "fallasmenores": "Fallas menores", "plieguesmenores": "Pliegues menores",
                  "diaclasasmenores": "Diaclasas menores", "diquesmenores": "Diques menores",
                  "estacionesgeologicas": "Estaciones geológicas", "pozoshidrocarburos": "Pozos de hidrocarburos",
                  "ugm": "Unidades geomorfológicas", "umg": "Unidades geomorfológicas",
                  "contactogeomorfologico": "Contactos geomorfológicos"}


class _Callado:
    def __enter__(self):
        self.antes = gdal.GetUseExceptions()
        gdal.UseExceptions()
        gdal.PushErrorHandler("CPLQuietErrorHandler")

    def __exit__(self, *a):
        gdal.PopErrorHandler()
        if not self.antes:
            gdal.DontUseExceptions()
        return False


# Planchas cuya geodatabase guarda en «Azimut» el RUMBO de la capa (regla de la mano derecha) y no la dirección del
# buzamiento: el dato buza a Azimut + 90°. En las demás «Azimut» ya es la dirección del buzamiento. Revisadas las 172
# geodatabases del índice el 26-dic-2026: contra el ángulo de los íconos del KMZ y, donde no hay KMZ, contra el
# ángulo con que el PDF oficial dibuja cada símbolo. La 193 salió del MXD. La 248 y la 321 (sectores que ni el PDF ni
# el KMZ muestran) quedan como dirección del buzamiento porque su Azimut va perpendicular a fallas y pliegues.
AZIMUT_ES_RUMBO = frozenset("""41 46 57 63 67 73 74 77 78 84 94 95 107 118 122 123 138 154 173 174 329 330 351 373
450 451 452 453 466 467 468 469 470 483 484 485 486 496 497 498 499 508 509 510""".split())


def poner_giro(plancha, capa):
    """giro_sgc en los datos estructurales de la geodatabase: hacia dónde buza el dato (o se hunde la lineación)."""
    campo = next((k for k in capa["campos"] if k.lower() in ("azimut", "azimut del plano axial")), None)
    if capa["tipo"] != "punto" or campo is None:
        return
    # en las lineaciones el azimut siempre es hacia donde se hunden (comprobado en la 74 y la 92)
    mas = 90 if str(plancha).upper() in AZIMUT_ES_RUMBO and "lineacion" not in capa["nombre"].lower() else 0
    for _, atr in capa["objetos"]:
        try:
            atr["giro_sgc"] = (float(str(atr.get(campo)).replace(",", ".")) + mas) % 360
        except ValueError:
            continue
    if "giro_sgc" not in capa["campos"]:
        capa["campos"].append("giro_sgc")


def _es_gdbtable(datos):
    return datos is not None and len(datos) >= 4 and datos[:4] in (b"\x03\x00\x00\x00", b"\x04\x00\x00\x00")


def elegir_capas(carpeta):
    """{nombre de la clase: (nombre legible, id de tabla)} de las capas de geología, leyendo el catálogo
    (a00000001) y GDB_Items (a00000004) ya bajados en la carpeta."""
    with _Callado():
        cat = ogr.Open(os.path.join(carpeta, "a00000001.gdbtable"))
        ids = {f["Name"]: f.GetFID() for f in cat.GetLayer(0)}
        cat = None
        rutas = {}
        try:
            it = ogr.Open(os.path.join(carpeta, "a00000004.gdbtable"))
            lyr = it.GetLayer(0)
            for f in lyr:
                if f["Path"] and f["Name"]:
                    rutas[f["Name"]] = f["Path"]
            it = None
        except Exception:
            pass
    elegidas = {}
    for nombre, ruta in rutas.items():
        if nombre not in ids or nombre.lower().endswith("anot") or "anno" in nombre.lower() \
                or nombre.startswith(("T_", "GDB_")):
            continue
        partes = [p for p in ruta.split("\\") if p]
        if len(partes) < 2:
            continue
        grupo = partes[0].lower()
        if grupo in GRUPOS_NUEVOS:
            if nombre.lower() in ("cortegeologico",):
                continue                       # la línea del corte, no es geología del mapa
            # «EstacionesGeologicas_1» (plancha 154) es la misma capa que «EstacionesGeologicas»: sin el «_1»
            # va a la misma tabla y no sale una capa aparte «Estaciones geologicas 1»
            base = re.sub(r"_\d+$", "", nombre)
            legible = NOMBRES_NUEVOS.get(base.lower()) or \
                re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base).replace("_", " ").capitalize()
        elif grupo[:3] in NOMBRES_VIEJOS and re.match(r"^[a-z]{3}_+[ptl]$", grupo):
            # modelo viejo: solo la clase principal del grupo (ucg_p_polygon, fge_l_arc…); las demás son
            # recortes y copias que dejaron al armar el mapa
            if not re.match(rf"^{grupo[:3]}_+[ptl]_{GEOM_VIEJOS[grupo[:3]]}$", nombre.lower()):
                continue                       # ucg_p_arc son los bordes de las unidades: no van
            legible = NOMBRES_VIEJOS[grupo[:3]]
        else:
            continue
        elegidas[nombre] = (legible, ids[nombre])
    return elegidas


def bajar(ruta_servidor, carpeta, bajar_archivo, cancelado=lambda: False):
    """Baja la geodatabase reducida a 'carpeta'. bajar_archivo(ruta_relativa_servidor) -> bytes | None.
    Devuelve {clase: nombre legible} o lanza RuntimeError si el SGC no la entrega."""
    os.makedirs(carpeta, exist_ok=True)
    for f in BASE:
        if cancelado():
            return {}
        destino = os.path.join(carpeta, f)
        if os.path.exists(destino) and os.path.getsize(destino) > 0:
            continue
        datos = bajar_archivo(f"{ruta_servidor}/{f}")
        if f == "a00000001.gdbtable" and not _es_gdbtable(datos):
            raise RuntimeError("el servidor del SGC no entrega esta geodatabase")
        if datos is not None and not datos.lstrip().startswith(b"<"):
            with open(destino, "wb") as fh:
                fh.write(datos)
    capas = elegir_capas(carpeta)
    if not capas:
        raise RuntimeError("la geodatabase no trae capas de geología reconocibles")
    for clase, (_, tid) in capas.items():
        for e in ("gdbtable", "gdbtablx"):
            if cancelado():
                return {}
            f = f"a{tid:08x}.{e}"
            destino = os.path.join(carpeta, f)
            if os.path.exists(destino) and os.path.getsize(destino) > 0:
                continue
            datos = bajar_archivo(f"{ruta_servidor}/{f}")
            if datos is not None and not datos.lstrip().startswith(b"<"):
                with open(destino, "wb") as fh:
                    fh.write(datos)
    return {c: n for c, (n, _) in capas.items()}


def color_unidad(simbolo):
    """Color pastel fijo para un símbolo de unidad (la geodatabase no guarda colores; van en el .mxd)."""
    import hashlib
    import colorsys
    h = int(hashlib.md5(str(simbolo).encode("utf-8")).hexdigest()[:6], 16)
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360.0, 0.30 + (h >> 9) % 25 / 100.0, 0.93)
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


def leer(carpeta, capas):
    """Capas de la geodatabase bajada: lista de dict(nombre, tipo, srs_wkt, campos, objetos=[(wkb, {campo: valor})]).
    Los campos salen con su nombre legible (alias) y los códigos traducidos con los dominios."""
    salida = []
    with _Callado():
        ds = gdal.OpenEx(carpeta, gdal.OF_VECTOR)
        dominios = {}
        for nd in ds.GetFieldDomainNames() or []:
            d = ds.GetFieldDomain(nd)
            if d is not None and d.GetDomainType() == ogr.OFDT_CODED:
                val = {str(k): v for k, v in (d.GetEnumeration() or {}).items() if v is not None}
                if any(str(k) != str(v) for k, v in val.items()):     # hay dominios que repiten el código
                    dominios[nd] = val

        def dominio_de_capa(clase):
            """Dominio del campo Codigo (va por subtipo, no en el campo): '06.00.Dom_Estratificacion'."""
            clave = re.sub(r"\s+", "", clase).lower()
            for nd, val in dominios.items():
                if re.sub(r"\s+", "", nd).lower().endswith("dom_" + clave):
                    return val
            return None

        for clase, legible in capas.items():
            try:
                lyr = ds.GetLayerByName(clase)
            except Exception:
                lyr = None
            if lyr is None or lyr.GetFeatureCount() == 0 or lyr.GetGeomType() == ogr.wkbNone:
                continue
            defn = lyr.GetLayerDefn()
            plano = ogr.GT_Flatten(lyr.GetGeomType())
            tipo = ("poligono" if plano in (ogr.wkbPolygon, ogr.wkbMultiPolygon) else
                    "linea" if plano in (ogr.wkbLineString, ogr.wkbMultiLineString) else "punto")
            campos, traducir = [], {}
            for k in range(defn.GetFieldCount()):
                fd = defn.GetFieldDefn(k)
                n = fd.GetName()
                if n.lower() in ("shape_length", "shape_area", "objectid", "visibilidad", "tipo") or \
                        n.lower().startswith(("shape_", "ruleid", "override")):
                    continue
                titulo = fd.GetAlternativeName() or n
                campos.append((n, titulo))
                if fd.GetDomainName() in dominios:
                    traducir[n] = dominios[fd.GetDomainName()]
            dom_codigo = dominio_de_capa(clase)
            if dom_codigo and any(n == "Codigo" for n, _ in campos):
                traducir["__clase"] = dom_codigo
            srs = lyr.GetSpatialRef()
            objetos = []
            oculta = next((defn.GetFieldDefn(k).GetName() for k in range(defn.GetFieldCount())
                           if defn.GetFieldDefn(k).GetName().lower() == "visibilidad"), None) if tipo == "punto" else None
            for f in lyr:
                g = f.GetGeometryRef()
                if g is None or g.IsEmpty():
                    continue
                g = g.Clone()
                g.FlattenTo2D()
                atr = {}
                for n, titulo in campos:
                    v = f.GetField(n)
                    if v is not None and n in traducir:
                        v = traducir[n].get(str(v), v)
                    atr[titulo] = "" if v is None else (v.strip() if isinstance(v, str) else v)
                if oculta:                     # el SGC no dibuja en su mapa los puntos con Visibilidad = 0
                    atr["En el mapa del SGC"] = "No" if str(f.GetField(oculta)) == "0" else "Sí"
                if "__clase" in traducir:
                    atr["Clase"] = traducir["__clase"].get(str(f.GetField("Codigo")), "")
                objetos.append((g.ExportToWkb(), atr))
            if not objetos:
                continue
            titulos = [t for _, t in campos] + (["Clase"] if "__clase" in traducir else []) + \
                (["En el mapa del SGC"] if oculta else [])
            salida.append(dict(nombre=legible, tipo=tipo, srs_wkt=srs.ExportToWkt() if srs else "",
                               campos=titulos, objetos=objetos))
        ds = None
    return salida
