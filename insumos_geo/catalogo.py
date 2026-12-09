"""Catálogo de capas del aplicativo. Cada capa vectorial es una capa ArcGIS REST consultable;
los DEM son teselas .gmg que se arman y recortan en el equipo.

Campos de cada capa vectorial:
  titulo  : campo (o expresión) corta que identifica el objeto
  desc    : campo con la descripción larga (se muestra completa)
  extra   : otros campos que vale la pena mostrar
  ocultar : campos internos que no se muestran
  tipo   : "imagen" para mapas que el SGC solo publica como imagen (atlas geoquímico, geofísica): se bajan
            recortados como GeoTIFF de color; con «consultable» el clic devuelve el valor del píxel
  partes  : [(url, (xmin, ymin, xmax, ymax))] cuando la misma capa está repartida en varios servicios
            (geología por departamentos): solo se consultan las partes que tocan el área
  pdf     : campos con enlaces a PDF que «Descargar» guarda junto al GeoPackage (planchas 1:100.000)
"""
SGC = "https://srvags.sgc.gov.co/arcgis/rest/services/"
IGAC = "https://mapas.igac.gov.co/server/rest/services/"
MGC23 = SGC + "Mapa_Geologico_Colombia/Mapa_Geologico_Colombia_V2023/FeatureServer/"
MGC07 = SGC + "Mapa_Geologico_Colombia/Mapa_Geologico_Colombia/MapServer/"
AGC = SGC +"Atlas_Geologico_Colombiano/Atlas_Geologico_Colombia/MapServer/"
DEP = SGC + "Geologia/Geologia_Por_Departamentos/MapServer/"
ECG = SGC + "Estado_Cartografia_Geologica/Estado_Catografia_Geologica/MapServer/"
MET = SGC + "Mapa_Metalogenico_2022/Mapa_Metalogenico_Colombia_2022/MapServer/"
ANOM = SGC + "Anomalias_Geoquimica/Anomalias_Geoquimicas_y_Potencial_Geoquimico/FeatureServer/"
DEPMIN = SGC + "Anomalias_Geoquimica/Depositos_Minerales/FeatureServer/"
AGQ = SGC + "Atlas_Geoquimico_V2018/Atlas_Geoquimico_de_Colombia_V2018/MapServer/"
GEOF = SGC + "Geofisica/Anomalias_Geofisicas_V2022/MapServer/"
OCULTOS = ["OBJECTID", "SHAPE.AREA", "SHAPE.LEN", "Shape__Area", "Shape__Length", "ESRI_OID", "fid", "RULEID",
           "OBJECTID_1", "OBJECTID_12", "Shape_Leng", "SHAPE_Leng", "Shape_Length", "Shape_Area", "Shape_Are",
           "Style_2022", "RULEID_1", "R", "G", "B"]

# Geología por departamentos: (departamento, id unidades, id fallas, id pliegues, extensión en EPSG:4686)
DEPARTAMENTOS = [
    ("Antioquia", 5, 4, 3, (-77.1196, 5.4302, -73.8736, 8.8653)),
    ("Arauca", 15, 14, 13, (-72.3683, 6.0344, -69.4212, 7.0989)),
    ("Atlántico", 25, 24, 23, (-75.2686, 10.2571, -74.7153, 11.0697)),
    ("Bolívar", 35, 34, 33, (-75.7938, 7.0054, -73.7519, 10.8145)),
    ("Boyacá", 44, 43, 42, (-74.6531, 4.6556, -71.9629, 7.0549)),
    ("Caldas", 52, 51, None, (-75.923, 4.8026, -74.6298, 5.7749)),
    ("Cesar", 61, 60, 59, (-74.1422, 7.6825, -72.8744, 10.8737)),
    ("Córdoba", 71, 70, 69, (-76.4953, 7.3651, -74.7922, 9.4369)),
    ("Cundinamarca", 80, 79, 78, (-74.8879, 3.6656, -73.0502, 5.8345)),
    ("La Guajira", 90, 89, 88, (-73.6662, 10.3946, -71.1154, 12.4554)),
    ("Huila", 111, 110, 109, (-76.6079, 1.5503, -74.4697, 3.7865)),
    ("Magdalena", 121, 120, 119, (-74.9409, 8.9276, -73.5425, 11.3464)),
    ("Meta", 130, 129, 128, (-74.8934, 1.6129, -71.0731, 4.9132)),
    ("Nariño", 140, 138, 139, (-78.9883, 0.3572, -76.8388, 2.6727)),
    ("Norte de Santander", 150, 149, 148, (-73.6353, 6.8665, -72.0245, 9.3356)),
    ("Putumayo", 160, 159, 158, (-77.2401, -0.563, -73.8479, 1.4784)),
    ("Risaralda", 168, 167, None, (-76.1959, 4.6623, -75.3771, 5.5868)),
    ("Santander", 178, 177, 176, (-74.5215, 5.7096, -72.4743, 8.136)),
    ("Tolima", 188, 187, 186, (-76.1074, 2.874, -74.4744, 5.3223)),
    ("Valle del Cauca", 198, 197, 196, (-77.5478, 3.0895, -75.7098, 4.9882)),
]


def _partes(columna):
    return [(DEP + str(d[columna]), d[4]) for d in DEPARTAMENTOS if d[columna] is not None]


# Atlas Geoquímico de Colombia 2018 (sedimentos activos): (símbolo, nombre, id de la imagen, unidad).
# La capa id+1 («Número de muestras utilizadas») está vacía en el servicio: la cobertura se sabe por la imagen.
ELEMENTOS = [
    ("Ag", "plata", 0, "mg/kg"), ("Al2O3", "óxido de aluminio", 2, "%"), ("As", "arsénico", 4, "mg/kg"),
    ("Au", "oro", 6, "µg/kg"), ("Ba", "bario", 8, "mg/kg"), ("Be", "berilio", 10, "mg/kg"),
    ("Bi", "bismuto", 12, "mg/kg"), ("CaO", "óxido de calcio", 14, "%"), ("Cd", "cadmio", 16, "mg/kg"),
    ("Ce", "cerio", 18, "mg/kg"), ("Co", "cobalto", 20, "mg/kg"), ("Cr", "cromo", 22, "mg/kg"),
    ("Cu", "cobre", 24, "mg/kg"), ("Cs", "cesio", 26, "mg/kg"), ("Dy", "disprosio", 28, "mg/kg"),
    ("Er", "erbio", 30, "mg/kg"), ("Eu", "europio", 32, "mg/kg"), ("Fe2O3", "óxido de hierro", 34, "%"),
    ("Ga", "galio", 36, "mg/kg"), ("Gd", "gadolinio", 38, "mg/kg"), ("Hg", "mercurio", 40, "µg/kg"),
    ("Ho", "holmio", 42, "mg/kg"), ("In", "indio", 44, "mg/kg"), ("K2O", "óxido de potasio", 46, "%"),
    ("La", "lantano", 48, "mg/kg"), ("Li", "litio", 50, "mg/kg"), ("Lu", "lutecio", 52, "mg/kg"),
    ("MgO", "óxido de magnesio", 54, "%"), ("Mn", "manganeso", 56, "mg/kg"), ("Mo", "molibdeno", 58, "mg/kg"),
    ("Na2O", "óxido de sodio", 60, "%"), ("Nb", "niobio", 62, "mg/kg"), ("Nd", "neodimio", 64, "mg/kg"),
    ("Ni", "níquel", 66, "mg/kg"), ("P2O5", "óxido de fósforo", 68, "%"), ("Pb", "plomo", 70, "mg/kg"),
    ("Pd", "paladio", 72, "mg/kg"), ("Pr", "praseodimio", 74, "mg/kg"), ("Pt", "platino", 76, "µg/kg"),
    ("Rb", "rubidio", 78, "mg/kg"), ("S", "azufre", 80, "%"), ("Sb", "antimonio", 82, "mg/kg"),
    ("Sc", "escandio", 84, "mg/kg"), ("Se", "selenio", 86, "mg/kg"), ("SiO2", "sílice", 88, "%"),
    ("Sm", "samario", 90, "µg/kg"), ("Sr", "estroncio", 92, "mg/kg"), ("Tb", "terbio", 94, "mg/kg"),
    ("Th", "torio", 96, "mg/kg"), ("TiO2", "óxido de titanio", 98, "%"), ("Tm", "tulio", 100, "mg/kg"),
    ("U", "uranio", 102, "mg/kg"), ("V", "vanadio", 104, "mg/kg"), ("Y", "itrio", 106, "mg/kg"),
    ("Yb", "iterbio", 108, "mg/kg"), ("Zn", "zinc", 110, "mg/kg"), ("Zr", "circonio", 112, "mg/kg"),
]

GRUPOS = [
    ("Geología (SGC, Mapa Geológico de Colombia 2023, 1:1.000.000)", [
        dict(clave="geo_uc", nombre="Unidades cronoestratigráficas", url=MGC23 + "733",
             titulo="SimboloUC", desc="Descripcion", extra=["Edad", "Comentarios", "CodigoUC"],
             colores="mgc2023_colores.json"),
        dict(clave="geo_fallas", nombre="Fallas", url=MGC23 + "704", titulo="NombreFalla", desc="Tipo", extra=[],
             lineas=("mgc2023_lineas.json", "Fallas")),
        dict(clave="geo_pliegues", nombre="Pliegues", url=MGC23 + "703", titulo="NombrePliegue", desc="Tipo", extra=[],
             lineas=("mgc2023_lineas.json", "Pliegues")),
    ]),
    ("Geología (SGC, Mapa Geológico de Colombia 2007, 1:1.000.000; la del menú Fuentes libres)", [
        dict(clave="mgc07_uc", nombre="Unidades cronoestratigráficas 2007", url=MGC07 + "24",
             titulo="MGUCR_SIMBL", desc="MGCUCR_DESCR", extra=["MAPA_PDF"], ocultar=["MGCUC_OBJECTID", "MGUCR_CODG"],
             alias={"MGUCR_SIMBL": "Símbolo", "MGCUCR_DESCR": "Descripción",
                    "MAPA_PDF": "Mapa en PDF (enlace antiguo de INGEOMINAS; los PDF vigentes están en «Planchas»)"}),
        dict(clave="mgc07_fallas", nombre="Fallas 2007", url=MGC07 + "8", titulo="MGFG_NOMBR_FALLA",
             desc="MGPST_TIPO_FALLA", extra=["MGPST_ACTV_FALLA", "EDA_CODG_EDAD"], ocultar=["MGFG_CODG_FGE", "NFG_CODG_NOMB"],
             lineas=("mgc2023_lineas.json", "Fallas")),
        dict(clave="mgc07_pliegues", nombre="Pliegues 2007", url=MGC07 + "9", titulo="MGPLI_NOMB_PLIEG",
             desc="MGPST_TIPO_PLIEG", extra=["MGPST_CARCT_PLIEG", "EDA_CODG_EDAD"], ocultar=["MGPLI_CODG_PLIEG"],
             lineas=("mgc2023_lineas.json", "Pliegues")),
    ]),
    ("Geología más detallada (SGC)", [
        dict(clave="agc_uc", nombre="Unidades cronoestratigráficas, Atlas Geológico 1:500.000", url=AGC + "13",
             titulo="AUCR_SIMBL", desc="ACUC_DESC", extra=["AEDA_INI_I", "AEDA_FIN_I", "APST_PROV", "MUNICIPIO",
                                                           "DEPARTAMENTO"],
             ocultar=["ACUC_OBJECTID", "AUCR_ULTIMO_USUARIO", "AUCR_ULTIMA_FECHA", "ANUC_OBJEC", "CODIGO_DAN",
                      "EDA_CODG_I", "EDA_CODG_F", "ACUC_SIMBL"]),
        dict(clave="agc_fallas", nombre="Fallas, Atlas Geológico 1:500.000", url=AGC + "11",
             titulo="NFG_CODG_NOMB", desc="APST_TIPO_FALLA", extra=["APST_ACTV_FALLA", "EDA_CODG_EDAD"],
             ocultar=["AFGE_ULTM_USUAR", "AFGE_ULTM_FECHA", "CODG_DANE"]),
        dict(clave="agc_pliegues", nombre="Pliegues, Atlas Geológico 1:500.000", url=AGC + "12",
             titulo="NOMB_PLIEG", desc="TIPO_PLIEG", extra=["CARCT_PLIEG", "EDA_CODG_EDAD"],
             ocultar=["ULTM_USUAR", "ULTM_FECHA", "CODG_DANE"]),
        dict(clave="dep_uc", nombre="Unidades geológicas, mapas departamentales (21 departamentos)",
             url=DEP + "5", partes=_partes(1), titulo="COD", desc="", extra=[],
             ocultar=["UCG_P_", "UCG_P_ID"], alias={"COD": "Unidad"}),
        dict(clave="dep_fallas", nombre="Fallas, mapas departamentales", url=DEP + "4", partes=_partes(2),
             titulo="", desc="", extra=[]),
        dict(clave="dep_pliegues", nombre="Pliegues, mapas departamentales", url=DEP + "3", partes=_partes(3),
             titulo="", desc="", extra=[]),
        dict(clave="planchas_100k", nombre="Planchas geológicas 1:100.000 (con mapa y memoria en PDF)",
             url=ECG + "0", titulo="ECG_NUMR_P", desc="ECG_NOMBRE", extra=["ECG_SIMBL", "ECG_AUTR_P"],
             pdf=[("ECG_URL_PL", "mapa"), ("ECG_URL_ME", "memoria")], contorno="'Plancha ' || to_int(\"ECG_NUMR_P\")",
             ocultar=["ECG_COD", "ECG_ULTIMO", "ECG_ULTIMA", "ECG_ESTADO", "ECG_CART_D", "ECG_FECH_E"],
             alias={"ECG_NUMR_P": "Plancha", "ECG_NOMBRE": "Nombre", "ECG_AUTR_P": "Autores",
                    "ECG_SIMBL": "Estado", "ECG_URL_PL": "Mapa (PDF)", "ECG_URL_ME": "Memoria explicativa (PDF)",
                    "ECG_VECTOR": "Ficha en el catálogo del SGC"}),
        # PRUEBA: el SGC publica, junto al PDF de muchas planchas, un KMZ con el mapa en vectores (unidades,
        # fallas, pliegues, contactos, datos estructurales…). Ver kmz_plancha.py.
        # Dos partes de los mismos KMZ (pedido de Sergio, 8 dic 2026): la estructural va aparte y solo se baja si
        # se marca. Qué capa va en cada parte lo decide kmz_plancha.parte(). Si se marcan las dos, se bajan juntas.
        dict(clave="planchas_kmz", nombre="Mapa editable de las planchas 1:100.000: geología (unidades, contactos)",
             url=ECG + "0", tipo="kmz", parte="geologia", titulo="ECG_NUMR_P", desc="", extra=[]),
        dict(clave="planchas_estructural",
             nombre="Mapa editable de las planchas 1:100.000: estructural (fallas, pliegues, datos estructurales)",
             url=ECG + "0", tipo="kmz", parte="estructural", titulo="ECG_NUMR_P", desc="", extra=[]),
    ]),
    ("Metalogenia (SGC, Mapa Metalogénico de Colombia 2022)", [
        dict(clave="met_ute", nombre="Unidades tectonoestratigráficas", url=MET + "1711",
             titulo="Cod_UTE", desc="Ley_UTE", extra=["UTE", "Fuente"], ocultar=["Proyecto", "Fecha"],
             alias={"Cod_UTE": "Código", "UTE": "Unidad", "Ley_UTE": "Descripción"}),
        dict(clave="met_depositos", nombre="Depósitos minerales (Mapa Metalogénico 2022)", url=MET + "1700",
             titulo="CODIGO_DEPOSITO", desc="DESC_DEP", extra=["ID_NOM_DEP", "IG_MUN", "IG_DEP", "D_CLAS_DEP",
                                                                 "D_TIP_DEP1", "D_PR_PAL1", "D_PR_PAL2", "D_PR_PAL3"]),
        dict(clave="met_distritos", nombre="Distritos metalogénicos", url=MET + "1703",
             titulo="Nombre", desc="Minerales_", extra=["Distrito"]),
        dict(clave="met_aluvial", nombre="Distritos aluviales", url=MET + "1709",
             titulo="DMM_NOMB_D", desc="METAL", extra=[], alias={"DMM_NOMB_D": "Distrito", "METAL": "Metal"}),
        dict(clave="met_cinturones", nombre="Cinturones metalogénicos", url=MET + "1701",
             titulo="Nombre", desc="", extra=[]),
        dict(clave="met_carbones", nombre="Áreas carboníferas", url=MET + "1706",
             titulo="SimboloUC", desc="Descripcio", extra=["Edad", "Leyenda_UT"]),
        dict(clave="met_fosfatos", nombre="Áreas con fosfatos", url=MET + "1707",
             titulo="SimboloUC", desc="Descripcio", extra=["Edad", "Leyenda_UT"]),
    ]),
    ("Geoquímica (SGC)", [
        dict(clave="gq_anomalias", nombre="Anomalías geoquímicas", url=ANOM + "1",
             titulo="ANOMALIA", desc="DESC_TEMAT", extra=["ELEM_PRINC", "ELEM_ASOCI", "TIPO_MINER", "MINERALES_",
                                                          "ALTERACION", "POTENCIAL", "DESC_GEOGR", "PROYECTO"]),
        dict(clave="gq_potencial", nombre="Zonas con potencial geoquímico", url=ANOM + "0",
             titulo="ZPQ_NOMBRE", desc="ZPQ_OBSERV", extra=["ZPQ_POTENC", "ZPQ_VALPOT", "ZPQ_GMI"]),
        dict(clave="gq_depositos", nombre="Depósitos minerales (catastro SGC)", url=DEPMIN + "0",
             titulo="ID_NOM_DEP", desc="DESC_DEP", extra=["IG_MUN", "IG_DEP", "PR_PPAL_1", "PR_PPAL_2", "PR_PPAL_3",
                                                          "MIN_PPAL_1", "MIN_PPAL_2", "CB_D_TIP_D", "IG_EST"]),
        dict(clave="gq_subprov", nombre="Subprovincias metalogénicas", url=DEPMIN + "1",
             titulo="PROVINCIA", desc="OBSERVACIO", extra=[]),
    ]),
    ("Geoquímica: Atlas Geoquímico 2018, sedimentos activos (imagen; clic = valor)", [
        dict(clave="agq_" + s.lower(), nombre=f"{s}, {n} ({u})", url=AGQ + str(i), tipo="imagen",
             consultable=True, unidad=u, titulo="Valor", desc="", extra=[])
        for s, n, i, u in ELEMENTOS
    ], False),
    ("Geofísica (SGC, anomalías geofísicas 2022)", [
        dict(clave="gf_lin_mag", nombre="Lineamientos magnéticos", url=GEOF + "6",
             titulo="Tipo", desc="", extra=["RUMBO", "Longitud"]),
        dict(clave="gf_dom_mag", nombre="Dominios magnéticos", url=GEOF + "8",
             titulo="CODIGO", desc="", extra=["INTENSIDAD", "TEXTURA"]),
        dict(clave="gf_dom_gamma", nombre="Dominios gamma espectrométricos", url=GEOF + "7",
             titulo="COD", desc="", extra=["K", "U", "Th", "Gamma"]),
        dict(clave="gf_imt", nombre="Magnetometría: intensidad magnética total (imagen)", url=GEOF + "10",
             tipo="imagen", consultable=False, titulo="", desc="", extra=[]),
        dict(clave="gf_rtp", nombre="Magnetometría: reducción al polo (imagen)", url=GEOF + "11",
             tipo="imagen", consultable=False, titulo="", desc="", extra=[]),
        dict(clave="gf_sa", nombre="Magnetometría: señal analítica (imagen)", url=GEOF + "12",
             tipo="imagen", consultable=False, titulo="", desc="", extra=[]),
        dict(clave="gf_k", nombre="Gamma: potasio (imagen)", url=GEOF + "14",
             tipo="imagen", consultable=False, titulo="", desc="", extra=[]),
        dict(clave="gf_th", nombre="Gamma: torio (imagen)", url=GEOF + "15",
             tipo="imagen", consultable=False, titulo="", desc="", extra=[]),
        dict(clave="gf_u", nombre="Gamma: uranio (imagen)", url=GEOF + "16",
             tipo="imagen", consultable=False, titulo="", desc="", extra=[]),
        dict(clave="gf_ternario", nombre="Gamma: ternario K-Th-U (imagen)", url=GEOF + "17",
             tipo="imagen", consultable=False, titulo="", desc="", extra=[]),
    ], False),
    ("Amenazas", [
        dict(clave="am_mm", nombre="Amenaza relativa por movimientos en masa 1:100.000 (SGC, SIMMA)",
             url=SGC + "SIMMA/ZonificacionAmenazaCache/MapServer/11",
             titulo="CATAME", desc="LEYENDA", extra=["PLANCHA", "MAPA"]),
        dict(clave="sus_mm", nombre="Susceptibilidad por movimientos en masa 1:100.000 (SGC, SIMMA)",
             url=SGC + "SIMMA/ZonificacionSusceptibilidadCache/MapServer/2",
             titulo="SUSMM", desc="LEYENDA", extra=["PLANCHA", "MAPA"]),
        dict(clave="inv_mm_pto", nombre="Inventario de movimientos en masa, puntos (SGC, SIMMA)",
             url=SGC + "SIMMA/Capas_Principales/MapServer/1",
             titulo="TIPO", desc="SUBTIPO", extra=["ETIQUETA_MAPA", "ID"], ocultar=["INV_MOVIMIENTO_MASA_ID",
             "F35DOV_TIPO_MOVIMIENTO_ID", "SUBTIPO_MOVIMIENTO_ID", "CLAS_MAPA"]),
        dict(clave="inv_mm_pol", nombre="Inventario de movimientos en masa, polígonos (SGC, SIMMA)",
             url=SGC + "SIMMA/Capas_Principales/MapServer/3",
             titulo="TIPO", desc="SUBTIPO", extra=["ETIQUETA_MAPA", "ID"], ocultar=["INV_MOVIMIENTO_MASA_ID",
             "F35DOV_TIPO_MOVIMIENTO_ID", "SUBTIPO_MOVIMIENTO_ID", "CLAS_MAPA"]),
        dict(clave="am_mm_mpio", nombre="Amenaza por movimientos en masa por municipio (SGC, nacional 1:100.000)",
             url=SGC + "Mapa_Nacional_Amenaza_Mov_Masa_100K/Mapa_Nacional_Amenaza_Movimientos_Masa_100K/FeatureServer/3",
             titulo="MUNICIPIO", desc="", extra=["DEPARTAMEN", "CATEGORIA", "SUM_BAJA", "SUM_MEDIA", "SUM_ALTA",
                                                  "SUM_MUY_AL", "AREA_KM", "CODIGO_DAN"],
             alias={"SUM_BAJA": "% amenaza baja", "SUM_MEDIA": "% amenaza media", "SUM_ALTA": "% amenaza alta",
                    "SUM_MUY_AL": "% amenaza muy alta", "AREA_KM": "Área del municipio (km²)",
                    "CATEGORIA": "Categoría", "DEPARTAMEN": "Departamento", "MUNICIPIO": "Municipio",
                    "CODIGO_DAN": "Código DANE"}),
        dict(clave="sis_nsr10", nombre="Zonas de amenaza sísmica NSR-10 (SGC)",
             url=SGC + "Zonas_amenaza_Sismica_NR10/Zonas_Amenaza_NSR_10/FeatureServer/1",
             titulo="VALOR", desc="", extra=[], ocultar=["ID"], alias={"VALOR": "Amenaza sísmica"}),
    ]),
    ("Geomorfología", [
        dict(clave="gmf", nombre="Unidades geomorfológicas 1:100.000 (SGC, SIMMA)",
             url=SGC + "SIMMA/UnidadesGeomorfologicasCache/MapServer/11",
             titulo="CODGMF", desc="DSCRIPCION", extra=["UNIGMF", "PLANCHA", "MAPA"],
             alias={"CODGMF": "Código", "UNIGMF": "Unidad geomorfológica", "DSCRIPCION": "Descripción"}),
    ]),
    ("Inundación", [
        dict(clave="inund_2011", nombre="Áreas afectadas por inundación, La Niña 2010-2011 (IGAC, 1:100.000)",
             url=IGAC + "ambiente/areasafectadasinundacionnina/MapServer/2", titulo="EMERGENCIA", desc="",
             extra=["AREA_HA"], ocultar=["FID", "SHAPE_Leng", "SHAPE_Area"],
             alias={"EMERGENCIA": "Emergencia", "AREA_HA": "Área del polígono IGAC (ha)",
                    "AREA_HA_REC": "Área dentro del área de trabajo (ha)"}),
    ]),
]

DEMS = [
    dict(clave="srtm30", nombre="SRTM 1″ (30 m)", url="https://data.bluemarblegeo.com/datasets/SRTM_30m/{z}/{x}/{y}.gmg",
         zmin=3, zmax=11),
    dict(clave="nasadem", nombre="NASADEM (30 m, SRTM + ASTER)",
         url="https://data.bluemarblegeo.com/datasets/NasaDem/{z}/{x}/{y}.gmg", zmin=0, zmax=11),
    dict(clave="aster3", nombre="ASTER GDEM v3 (30 m)",
         url="https://data.bluemarblegeo.com/datasets/ASTER_GDEM_V3_TILES/{z}/{x}/{y}.gmg", zmin=0, zmax=10),
    dict(clave="srtm90", nombre="SRTM 3″ (90 m)",
         url="https://www.globalmapper.com/datasets/SRTM90m_tiled_new/{z}/{x}/{y}.gmg", zmin=0, zmax=9),
    dict(clave="ned10", nombre="NED 10 m (solo EE. UU.)",
         url="https://www.globalmapper.com/datasets/ned_10m/{z}/{x}/{y}.gmg", zmin=3, zmax=13),
]


def todas():
    for grupo in GRUPOS:
        yield from grupo[1]


def es_imagen(capa):
    return capa.get("tipo") == "imagen"
