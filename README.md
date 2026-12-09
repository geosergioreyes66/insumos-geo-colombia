# Insumos geo Colombia (plugin de QGIS)

Un panel de QGIS para armar la información geológica de un área de trabajo en Colombia: se elige el área, se marcan
las capas y el plugin las trae recortadas, con su simbología y con los atributos legibles.

Reúne en una sola ventana servicios públicos del Servicio Geológico Colombiano (SGC) y del IGAC que normalmente
hay que buscar uno por uno, además de las planchas geológicas 1:100.000 del SGC en formato editable.

Versión 1.6.1 · QGIS 3.34 o posterior (probado en QGIS 4) · Licencia GPL v2 o posterior

## Qué hace

**1. Área de trabajo.** Lo que se ve en pantalla, una capa de polígonos del proyecto, un archivo (shp, gpkg,
geojson, kml/kmz, dxf…) o un polígono dibujado en el mapa, a mano alzada o por vértices.

**2. Capas disponibles**

- Geología: Mapa Geológico de Colombia 2023 y 2007, Atlas Geológico 1:500.000 y mapas geológicos departamentales.
- Planchas geológicas 1:100.000 del SGC:
  - mapa editable (unidades, contactos, estaciones) y, aparte, la parte estructural (fallas, pliegues, datos
    estructurales), desde los KMZ y las geodatabases que publica el SGC;
  - rellenos de las unidades según la carta de colores oficial del SGC;
  - mapa y memoria en PDF; el mapa se ubica en su sitio como GeoTIFF;
  - ajuste manual con puntos de control para las planchas que queden corridas.
- Metalogenia: Mapa Metalogénico de Colombia 2022.
- Geoquímica: anomalías, zonas con potencial y Atlas Geoquímico 2018 (57 elementos; con clic da el valor en el punto).
- Geofísica: anomalías magnéticas y gamma 2022.
- Amenazas: movimientos en masa (SIMMA, 1:100.000) y zonas de amenaza sísmica NSR-10.
- Geomorfología: unidades geomorfológicas 1:100.000 (SIMMA).
- Inundación: áreas afectadas por La Niña 2010-2011 (IGAC).
- Modelos de elevación: SRTM 30 y 90 m, NASADEM, ASTER GDEM v3 y NED 10 m, recortados al área.

**3. Tres botones**

- **Consultar con clic:** ficha de todas las capas marcadas en el punto, con los códigos traducidos a texto.
- **Ver en el mapa:** trae lo que hay dentro del área una sola vez y lo deja fijo. Al hacer zoom no se vuelve a
  descargar nada.
- **Descargar recortado:** un GeoPackage con una tabla por capa (recortada, con estilo, áreas en hectáreas o
  longitudes en km y metadatos) y un GeoTIFF por cada modelo de elevación, en el sistema de coordenadas del proyecto.

## Instalación

1. Descargue el zip de la última versión (`insumos_geo-1.6.12.zip`) en la sección [Releases](https://github.com/geosergioreyes66/insumos-geo-colombia/releases).
2. En QGIS: *Complementos › Administrar e instalar complementos › Instalar a partir de ZIP*, elija el archivo e
   instale.
3. El panel se abre con su botón en la barra de herramientas o en *Complementos › Insumos geo Colombia*.

También puede copiar la carpeta `insumos_geo` de este repositorio en la carpeta de complementos de su perfil de QGIS
(*Configuración › Perfiles de usuario › Abrir la carpeta del perfil activo*, luego `python/plugins`).

Necesita conexión a internet: todo se consulta en línea, en los servicios de cada entidad.

## Límites que conviene conocer

- Los servicios del SGC y del IGAC a veces tardan o no responden. Si una capa falla, el plugin sigue con las demás y
  avisa cuál.
- Muchos PDF de las planchas no traen coordenadas. El plugin las calcula a partir del recuadro, la cuadrícula y la
  retícula del propio mapa; en la mayoría queda a decenas de metros, pero algunas pueden quedar corridas. Para eso
  está el ajuste con puntos de control.
- Varias planchas de la Orinoquía y la Amazonía no tienen cartografía geológica 1:100.000 publicada; ahí conviene
  usar el Atlas 1:500.000 o el mapa 2023.
- Los datos son de cada entidad, no de este plugin. Respete sus condiciones de uso y cítelas en sus trabajos.

## Fuentes

- Servicio Geológico Colombiano: servicios ArcGIS REST (`srvags.sgc.gov.co`) y repositorio de planchas
  (`recordcenter.sgc.gov.co`).
- Instituto Geográfico Agustín Codazzi: `mapas.igac.gov.co`.

## Comentarios y errores

Si algo no funciona o falta una capa, abra un [issue](https://github.com/geosergioreyes66/insumos-geo-colombia/issues)
con la plancha o el área que estaba consultando y el mensaje de QGIS.

## Apoye el proyecto

El plugin es gratis. Si le sirve, puede apoyarlo con una donación: ayuda a mantenerlo y a sumar fuentes nuevas.

**[♥ Donar por PayPal](https://www.paypal.com/paypalme/sreyes0612)**

¿Necesita apoyo con sus trámites mineros? **[ORIGENIX Ingeniería y Consultoría](https://origenix.com.co)**:
formalización minera, gestión ambiental y geociencias.

## Autor

Sergio Reyes, geólogo. Desarrollado con ayuda de Claude (Anthropic).

## Licencia

Este programa es software libre: puede redistribuirlo y modificarlo bajo los términos de la Licencia Pública General
GNU, versión 2 o, a su elección, cualquier versión posterior. Se distribuye sin ninguna garantía. Vea el archivo
[LICENSE](LICENSE).
