"""Words and number formats printed on maps, in Brazilian Portuguese or English.

Reports default to Portuguese, the language of the people who read them; the
English version serves international readers. Every label lives in one table,
so adding a language means adding one column.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Final

from geosuite.domain.provenance import Provenance


class Language(StrEnum):
    """Language of the text printed on maps and reports."""

    PT_BR = "pt"
    EN = "en"


_LABELS: Final[dict[str, tuple[str, str]]] = {
    # sheet titles and panel headings
    "location_map": ("MAPA DE LOCALIZAÇÃO", "LOCATION MAP"),
    "location_map_product": ("Mapa de localização", "Location map"),
    "situation": ("SITUAÇÃO", "LOCATION"),
    "statistics": ("QUADRO DE ESTATÍSTICAS", "STATISTICS"),
    "legend": ("CONVENÇÕES CARTOGRÁFICAS", "LEGEND"),
    "stamp": ("INFORMAÇÕES TÉCNICAS", "TECHNICAL INFORMATION"),
    # unit kinds
    "kind_municipality": ("Município", "Municipality"),
    "kind_state": ("Estado", "State"),
    "kind_region": ("Região", "Region"),
    "kind_rural_property": ("Imóvel rural", "Rural property"),
    "kind_custom": ("Área", "Area"),
    "brazil": ("Brasil", "Brazil"),
    # statistics rows
    "unit": ("Unidade", "Unit"),
    "kind": ("Tipo", "Type"),
    "code": ("Código IBGE", "IBGE code"),
    "region": ("Região", "Region"),
    "area": ("Área", "Area"),
    "perimeter": ("Perímetro", "Perimeter"),
    "centroid": ("Centroide", "Centroid"),
    "extent": ("Extensão", "Extent"),
    "map_crs": ("CRS do mapa", "Map CRS"),
    "legal_amazon": ("Amazônia Legal", "Legal Amazon"),
    "legal_amazon_full": ("integral", "entirely"),
    "legal_amazon_partial": ("parcial", "partly"),
    "legal_amazon_none": ("fora", "outside"),
    # legend items
    "aoi_boundary": ("Limite", "Boundary"),
    "graticule": ("Coordenadas geográficas (SIRGAS 2000)", "Geographic grid (SIRGAS 2000)"),
    "context_states": ("Unidades da Federação", "Brazilian states"),
    "state_boundaries": ("Limites estaduais (IBGE)", "State boundaries (IBGE)"),
    "highlight": ("Área de interesse", "Area of interest"),
    "basemap_esri": ("Imagem de satélite (Esri World Imagery)", "Satellite image (Esri)"),
    "basemap_osm": ("Mapa de ruas (OpenStreetMap)", "Street map (OpenStreetMap)"),
    "basemap_none": ("Sem mapa de fundo", "No basemap"),
    # stamp rows
    "product": ("Produto", "Product"),
    "boundaries": ("Limites", "Boundaries"),
    "situation_source": ("Situação", "Insets"),
    "basemap": ("Mapa de fundo", "Basemap"),
    "projection": ("Projeção", "Projection"),
    "datum": ("Datum", "Datum"),
    "scale": ("Escala", "Scale"),
    "printed_on": ("impresso em", "printed on"),
    "author": ("Responsável", "Author"),
    "organization": ("Instituição", "Organization"),
    "date": ("Data", "Date"),
    "generated_with": ("Gerado com", "Made with"),
    "accessed": ("acesso em", "accessed"),
    # land use and land cover report
    "land_cover_map": ("USO E COBERTURA DA TERRA", "LAND USE AND LAND COVER"),
    "land_cover_summary": ("RESUMO MULTITEMPORAL", "MULTITEMPORAL SUMMARY"),
    "land_cover_product": ("Mapa de uso e cobertura da terra", "Land use and land cover map"),
    "land_cover_summary_product": (
        "Resumo multitemporal de uso e cobertura da terra",
        "Multitemporal land use and land cover summary",
    ),
    "land_cover_classes": ("CLASSES DE COBERTURA E USO", "LAND COVER CLASSES"),
    "land_cover_data": ("Uso e cobertura", "Land cover"),
    "year": ("Ano", "Year"),
    "unit_area": ("Área da unidade", "Unit area"),
    "mapped_area": ("Área mapeada", "Mapped area"),
    "native_vegetation": ("Vegetação nativa", "Native vegetation"),
    "changed_area": ("Área alterada", "Changed area"),
    "since": ("desde", "since"),
    "other_classes": ("Outras classes", "Other classes"),
    "areas_by_class": ("ÁREAS POR CLASSE ({unit})", "AREA BY CLASS ({unit})"),
    "main_transitions": ("PRINCIPAIS TRANSIÇÕES ({unit})", "MAIN TRANSITIONS ({unit})"),
    "unit_ha": ("ha", "ha"),
    "unit_thousand_ha": ("mil ha", "thousand ha"),
    "notes": ("OBSERVAÇÕES", "NOTES"),
    "share_by_group": (
        "Participação das classes de nível 1 (% da área mapeada)",
        "Share of the level-1 classes (% of the mapped area)",
    ),
    "net_change": ("Variação líquida por classe (ha)", "Net change by class (ha)"),
    "area_by_class_chart": ("Área por classe (ha)", "Area by class (ha)"),
    "no_change": ("Nenhuma mudança entre os anos", "No change between the years"),
    "note_method": (
        "Áreas somadas no Google Earth Engine com a área real de cada pixel "
        "(ee.Image.pixelArea), na grade nativa de {scale} m.",
        "Areas summed in Google Earth Engine with the true area of each pixel "
        "(ee.Image.pixelArea), on the native {scale} m grid.",
    ),
    "note_poorly_mapped": (
        "{year}: apenas {share} da unidade tem classe (litoral, fronteira ou sem observação).",
        "{year}: only {share} of the unit has a class (coast, border or no observation).",
    ),
    "note_unknown_classes": (
        "Classes fora da legenda da {edition}: {classes}.",
        "Classes not in the {edition} legend: {classes}.",
    ),
    # raster theme reports (slope, soil, climate, vegetation, forests)
    "theme_summary": ("RESUMO", "SUMMARY"),
    "period": ("Período", "Period"),
    "mean_word": ("média", "mean"),
    "median_range": ("Mediana (P10 a P90)", "Median (P10 to P90)"),
    "min_max": ("Mínimo a máximo", "Minimum to maximum"),
    "total": ("Total", "Total"),
    "to": ("a", "to"),
    "dominant_class": ("Classe predominante", "Dominant class"),
    "analysis_scale": ("Escala de análise", "Analysis scale"),
    "data_scenes": ("Cenas avaliadas", "Scenes surveyed"),
    "share_of_mapped": (
        "Participação de cada classe (% da área mapeada)",
        "Share of each class (% of the mapped area)",
    ),
    "share_of_unit": (
        "Participação de cada classe (% da unidade)",
        "Share of each class (% of the unit)",
    ),
    "distribution": ("{name}: distribuição (% da área)", "{name}: distribution (% of the area)"),
    "median_line": ("mediana", "median"),
    "period_mean": ("média", "mean"),
    "scene_availability": (
        "Cenas Sentinel-2 sobre a unidade em {year}",
        "Sentinel-2 scenes over the unit in {year}",
    ),
    "scenes_all": ("Todas as cenas", "All scenes"),
    "scenes_clear": ("Menos de {cloud}% de nuvens", "Under {cloud}% clouds"),
    "chosen_month": ("mês do mapa", "month mapped"),
    "totals_chart": ("Totais ({unit})", "Totals ({unit})"),
    "no_data": ("Sem dados na unidade", "No data in the unit"),
    "note_theme_method": (
        "Áreas e estatísticas calculadas no Google Earth Engine com a área real de cada "
        "pixel (ee.Image.pixelArea), em pixels de {scale} m; quantis e extremos a partir do "
        "histograma de área, em intervalos de {width}.",
        "Areas and statistics computed in Google Earth Engine with the true area of each "
        "pixel (ee.Image.pixelArea), on {scale} m pixels; quantiles and extremes from the "
        "area histogram, in steps of {width}.",
    ),
    "note_gap": (
        "Apenas {share} da unidade tem valor (litoral, fronteira, água ou sem observação).",
        "Only {share} of the unit has a value (coast, border, water or no observation).",
    ),
    "note_open_top": (
        "Parte da unidade passa de {value}: o máximo indicado é um piso.",
        "Part of the unit exceeds {value}: the maximum shown is a floor.",
    ),
    # vector theme reports (soils, geomorphology, vegetation, biomes, hydrography)
    "mapping_scale": ("Escala do mapeamento", "Mapping scale"),
    "features_read": ("Feições lidas", "Features read"),
    "classes_found": ("Classes na unidade", "Classes in the unit"),
    "share_of_mapped_short": ("% da área mapeada", "% of the mapped area"),
    "note_vector_method": (
        "Polígonos lidos do serviço WFS do IBGE e recortados pela unidade; áreas em SIRGAS "
        "2000 / Brazil Albers (EPSG:10857), a projeção das áreas oficiais do IBGE.",
        "Polygons read from the IBGE WFS service and cut to the unit; areas in SIRGAS 2000 "
        "/ Brazil Albers (EPSG:10857), the projection of the IBGE official areas.",
    ),
    "note_vector_gap": (
        "Apenas {share} da unidade tem classe: os limites do mapeamento diferem da malha "
        "municipal do IBGE.",
        "Only {share} of the unit has a class: the limits of the mapping differ from the "
        "IBGE mesh.",
    ),
    "note_other_classes": (
        "{count} classes menores ({share} da área mapeada) aparecem no mapa como outras classes.",
        "{count} smaller classes ({share} of the mapped area) appear on the map as other classes.",
    ),
    "note_class_names": (
        "Nomes das classes como o IBGE os publica.",
        "Class names as IBGE publishes them, in Portuguese.",
    ),
    "drainage_heading": (
        "REDE DE DRENAGEM (ORDEM DE STRAHLER)",
        "DRAINAGE NETWORK (STRAHLER ORDER)",
    ),
    "strahler_order": ("Ordem {order}", "Order {order}"),
    "strahler_order_up": ("Ordem {order} ou maior", "Order {order} or higher"),
    "strahler_unknown": ("Sem ordem", "No order"),
    "spring": ("Nascente", "Spring"),
    "network": ("Rede", "Network"),
    "network_length": ("Comprimento da rede", "Network length"),
    "drainage_density": ("Densidade de drenagem", "Drainage density"),
    "springs": ("Nascentes", "Springs"),
    "spring_density": ("Densidade de nascentes", "Spring density"),
    "stretches": ("Trechos", "Stretches"),
    "max_order": ("Maior ordem de Strahler", "Highest Strahler order"),
    "domain_length": ("Domínio {domain}", "{domain} domain"),
    "length_by_order": ("Comprimento por ordem de Strahler (km)", "Length by Strahler order (km)"),
    "longest_rivers": ("Rios mais extensos na unidade (km)", "Longest rivers in the unit (km)"),
    "rivers_heading": ("RIOS PRINCIPAIS (km)", "MAIN RIVERS (km)"),
    "note_drainage_unit": (
        "Rede {network} escolhida pela área da unidade (5k até {limit} km², 50k acima).",
        "{network} network chosen by the area of the unit (5k up to {limit} km², 50k above).",
    ),
    "note_drainage_forced": (
        "Rede {network} pedida com --network.",
        "{network} network asked with --network.",
    ),
    # CAR reports: one property and the dossier of a municipality
    "car_property_title": ("CARACTERIZAÇÃO DO IMÓVEL (CAR)", "CAR PROPERTY CHARACTERIZATION"),
    "car_property_product": (
        "Caracterização de imóvel rural do CAR",
        "CAR rural property characterization",
    ),
    "car_property_summary": ("ÁREAS E RESERVA LEGAL", "AREAS AND LEGAL RESERVE"),
    "car_themes_heading": ("TEMAS DECLARADOS NO CAR", "THEMES DECLARED IN THE CAR"),
    "car_perimeter": ("Limite do imóvel (CAR)", "Property boundary (CAR)"),
    "car_code": ("Código CAR", "CAR code"),
    "car_status": ("Situação", "Status"),
    "car_condition": ("Condição", "Condition"),
    "car_kind": ("Tipo", "Type"),
    "car_municipality": ("Município", "Municipality"),
    "car_modules": ("Módulos fiscais", "Fiscal modules"),
    "car_declared_area": ("Área declarada", "Declared area"),
    "car_measured_area": ("Área medida", "Measured area"),
    "car_created": ("Inscrição", "Registered on"),
    "car_updated": ("Atualização", "Updated on"),
    "car_measured_in": ("Áreas medidas em", "Areas measured in"),
    "car_perimeters": ("Imóveis (CAR)", "Properties (CAR)"),
    "car_themes": ("Temas (CAR)", "Themes (CAR)"),
    "car_biomes": ("Biomas", "Biomes"),
    "car_areas_heading": ("QUADRO GERAL DE ÁREAS (ha)", "GENERAL TABLE OF AREAS (ha)"),
    "car_themes_detail": ("TEMAS DECLARADOS (ha)", "DECLARED THEMES (ha)"),
    "car_no_themes": ("Nenhum tema declarado", "No theme declared"),
    "car_other_themes": ("Outros temas", "Other themes"),
    "car_declared_short": ("declarada", "declared"),
    "car_reserve_heading": ("BALANÇO DE RESERVA LEGAL (ha)", "LEGAL RESERVE BALANCE (ha)"),
    "car_reserve_required": ("RL exigida (art. 12)", "Required RL (art. 12)"),
    "car_reserve_declared": ("RL declarada", "Declared RL"),
    "car_reserve_native": ("RL com vegetação nativa", "RL with native vegetation"),
    "car_reserve_balance": ("Saldo", "Balance"),
    "car_reserve_effective": ("Percentual efetivo", "Effective share"),
    "reserve_surplus": ("superávit", "surplus"),
    "reserve_compliant": ("atende ao mínimo", "meets the minimum"),
    "reserve_deficit": ("déficit", "deficit"),
    "legal_amazon_in": ("Amazônia Legal", "Legal Amazon"),
    "legal_amazon_out": ("fora da Amazônia Legal", "outside the Legal Amazon"),
    "biome_unknown": ("Bioma não mapeado", "Biome not mapped"),
    "typology_forest": ("floresta", "forest"),
    "typology_cerrado": ("cerrado", "cerrado"),
    "typology_general_fields": ("campos gerais", "general fields"),
    "car_chart_areas": ("Quadro de áreas (% do imóvel)", "Areas (% of the property)"),
    "car_chart_reserve": ("Reserva Legal (ha)", "Legal Reserve (ha)"),
    "car_unknown": ("sem informação", "not stated"),
    "car_outlined_note": (
        "APP e hidrografia com contorno realçado para aparecerem na escala do mapa",
        "APP and water outlined so they show at the map scale",
    ),
    "note_car_utm": (
        "Áreas medidas no plano da zona UTM do imóvel ({crs}), como o SICAR as declara; "
        "cada tema é recortado pelo limite do imóvel e os polígonos de um mesmo grupo são "
        "dissolvidos, de modo que sobreposições contam uma vez.",
        "Areas measured on the plane of the UTM zone of the property ({crs}), as the SICAR "
        "declares them; every theme is cut to the property boundary and the polygons of a "
        "group are dissolved, so overlaps count once.",
    ),
    "note_car_reserve": (
        "RL exigida ponderada por área (Lei 12.651/2012, art. 12, § 2º): cada parte do "
        "imóvel em um bioma do IBGE (1:250.000), dentro ou fora da Amazônia Legal (LC "
        "124/2007), tem o seu percentual; a v1 escolhia um único percentual para o imóvel.",
        "Required RL weighted by area (Lei 12.651/2012, art. 12, para. 2): each part of the "
        "property in an IBGE biome (1:250,000), inside or outside the Legal Amazon (LC "
        "124/2007), keeps its own share; v1 picked one share for the whole property.",
    ),
    "note_car_typology": (
        "Na Amazônia Legal, a formação (floresta, cerrado ou campos gerais) é aproximada "
        "pelo bioma.",
        "Inside the Legal Amazon, the formation (forest, cerrado or general fields) is "
        "approximated by the biome.",
    ),
    "note_car_scope": (
        "Fora do balanço: reduções do art. 12, §§ 4º e 5º, cômputo de APP na RL (art. 15), "
        "regras de transição (arts. 67 e 68) e desconto de servidões administrativas.",
        "Left out of the balance: the reductions of art. 12, paras. 4 and 5, counting APP in "
        "the RL (art. 15), the transitional rules (arts. 67 and 68) and easement discounts.",
    ),
    "note_car_small": (
        "Imóvel de até 4 módulos fiscais: se em 22/07/2008 a vegetação nativa era menor que o "
        "percentual exigido, a RL pode ser essa vegetação (art. 67).",
        "Property of up to 4 fiscal modules: if its native vegetation on 2008-07-22 was "
        "below the required share, the RL may be that vegetation (art. 67).",
    ),
    "note_car_copy": (
        "Perímetros da cópia GeoParquet do SICAR publicada pelo WRI no Source Cooperative "
        "(licença other); pode estar desatualizada em relação ao SICAR.",
        "Perimeters from the GeoParquet copy of the SICAR published by WRI on Source "
        "Cooperative (license other); it may lag behind the SICAR.",
    ),
    "note_car_archive": (
        "Perímetro e temas lidos do arquivo baixado da consulta pública do SICAR.",
        "Perimeter and themes read from the file downloaded from the SICAR public consultation.",
    ),
    "note_car_declared": (
        "A área declarada de um tema pode diferir da medida quando o polígono ultrapassa o "
        "limite do imóvel.",
        "The declared area of a theme may differ from the measured one when its polygon "
        "goes past the property boundary.",
    ),
    "car_dossier_title": ("DOSSIÊ CAR MUNICIPAL", "MUNICIPAL CAR DOSSIER"),
    "car_dossier_product": ("Dossiê CAR do município", "Municipal CAR dossier"),
    "car_dossier_summary": ("RESUMO DO CADASTRO", "REGISTRY SUMMARY"),
    "car_status_heading": ("IMÓVEIS POR SITUAÇÃO", "PROPERTIES BY STATUS"),
    "car_size_heading": ("IMÓVEIS POR TAMANHO", "PROPERTIES BY SIZE"),
    "car_kind_heading": ("IMÓVEIS POR TIPO", "PROPERTIES BY TYPE"),
    "car_largest_heading": ("MAIORES IMÓVEIS (ha)", "LARGEST PROPERTIES (ha)"),
    "car_registrations": ("Imóveis cadastrados", "Registered properties"),
    "car_declared_total": ("Área declarada (todos)", "Declared area (all)"),
    "car_active_area": ("Área declarada (ativos)", "Declared area (active)"),
    "car_active_cover": ("Município coberto por ativos", "Municipality covered by active"),
    "car_active_overlap": ("Sobreposição entre ativos", "Overlap among active"),
    "car_municipal_area": ("Área do município", "Municipality area"),
    "car_count_area": ("{count} imóveis, {area} ha", "{count} properties, {area} ha"),
    "car_chart_status": ("Imóveis por situação (número)", "Properties by status (count)"),
    "car_chart_size": ("Área declarada por tamanho (ha)", "Declared area by size (ha)"),
    "car_chart_condition": ("Imóveis por condição (número)", "Properties by condition (count)"),
    "note_car_membership_wfs": (
        "Imóveis com o código IBGE do município no SICAR (cod_municipio_ibge), em qualquer "
        "situação; um perímetro pode passar do limite municipal.",
        "Properties with the IBGE code of the municipality in the SICAR (cod_municipio_ibge), "
        "whatever their status; a perimeter may cross the municipal limit.",
    ),
    "note_car_membership_prefix": (
        "Imóveis cujo código CAR começa pela UF e pelo código IBGE do município (a cópia não "
        "tem o código IBGE).",
        "Properties whose CAR code starts with the state and the IBGE code of the "
        "municipality (the copy has no IBGE code).",
    ),
    "note_car_dossier_areas": (
        "Áreas por grupo somam as áreas declaradas; a cobertura do município e a sobreposição "
        "entre ativos são medidas em {crs}, sobreposições contadas uma vez.",
        "Areas by group sum the declared areas; the cover of the municipality and the overlap "
        "among active properties are measured in {crs}, overlaps counted once.",
    ),
    "note_car_size": (
        "Tamanho em módulos fiscais (Lei 8.629/1993, art. 4): minifúndio < 1, pequena 1 a 4, "
        "média 4 a 15, grande > 15.",
        "Size in fiscal modules (Lei 8.629/1993, art. 4): minifundium < 1, small 1 to 4, "
        "medium 4 to 15, large > 15.",
    ),
    "note_car_tables": (
        "A lista de todos os imóveis está no CSV e no GeoPackage ao lado do PDF (a v1 "
        "imprimia 25 imóveis por página).",
        "Every property is listed in the CSV and the GeoPackage next to the PDF (v1 printed "
        "25 properties per page).",
    ),
    # integrated dossier
    "dossier_title": ("DOSSIÊ TERRITORIAL", "TERRITORIAL DOSSIER"),
    "dossier_product": ("Dossiê territorial", "Territorial dossier"),
    "dossier_contents": ("SUMÁRIO", "CONTENTS"),
    "dossier_contents_page": ("Sumário", "Contents"),
    "dossier_column_pages": ("Págs.", "Pages"),
    "dossier_column_theme": ("Tema", "Theme"),
    "dossier_column_source": ("Fonte", "Source"),
    "dossier_column_highlight": ("Destaque", "Highlight"),
    "dossier_contents_note": (
        "Páginas do PDF, contadas a partir deste sumário.",
        "Pages of the PDF, counted from these contents.",
    ),
    "dossier_contents_overflow": (
        "O sumário continua no JSON do dossiê.",
        "The contents go on in the JSON of the dossier.",
    ),
    "dossier_summary": ("QUADRO DO DOSSIÊ", "DOSSIER SUMMARY"),
    "dossier_themes": ("Temas", "Themes"),
    "dossier_themes_count": ("{done} de {asked}", "{done} of {asked}"),
    "dossier_pages": ("Páginas", "Pages"),
    "dossier_paper": ("Papel", "Paper"),
    "dossier_notes": ("OBSERVAÇÕES", "NOTES"),
    "dossier_note_sources": (
        "Fontes, escalas e datas de cada tema estão no carimbo das suas páginas.",
        "Sources, scales and dates of each theme are in the stamp of its pages.",
    ),
    "dossier_note_missing": (
        "{count} tema(s) pedido(s) não entrou(aram): o motivo está no sumário.",
        "{count} theme(s) asked for are left out: the reason is in the contents.",
    ),
    "dossier_note_data": (
        "Os dados de cada tema (JSON, CSV, GeoPackage) estão na pasta {folder}.",
        "The data of each theme (JSON, CSV, GeoPackage) is in the folder {folder}.",
    ),
    "dossier_left_out": ("—", "—"),
    "dossier_failed": ("não gerado: {reason}", "not made: {reason}"),
    "dossier_not_for_vector": (
        "não se aplica: lido para municípios, estados e imóveis do CAR",
        "does not apply: read for municipalities, states and CAR properties",
    ),
    "dossier_not_for_car": (
        "não se aplica: feito para municípios e imóveis do CAR",
        "does not apply: made for municipalities and CAR properties",
    ),
    "dossier_page_map": ("Mapa", "Map"),
    "dossier_page_summary": ("Resumo", "Summary"),
    "dossier_section_location": ("Localização", "Location"),
    "dossier_section_land_cover": ("Uso e cobertura da terra", "Land use and land cover"),
    "dossier_section_slope": ("Declividade", "Slope"),
    "dossier_section_soil_texture": ("Textura do solo", "Soil texture"),
    "dossier_section_soil_carbon": ("Carbono orgânico do solo", "Soil organic carbon"),
    "dossier_section_precipitation": ("Precipitação", "Precipitation"),
    "dossier_section_surface_temperature": (
        "Temperatura de superfície",
        "Land surface temperature",
    ),
    "dossier_section_ndvi": ("NDVI", "NDVI"),
    "dossier_section_evi": ("EVI", "EVI"),
    "dossier_section_forest_type": ("Tipologia florestal", "Forest type"),
    "dossier_section_tree_proximate_people": (
        "Pessoas próximas a árvores",
        "People near trees",
    ),
    "dossier_section_soils": ("Solos", "Soils"),
    "dossier_section_geomorphology": ("Geomorfologia", "Geomorphology"),
    "dossier_section_vegetation": ("Vegetação", "Vegetation"),
    "dossier_section_biomes": ("Biomas", "Biomes"),
    "dossier_section_hydrography": ("Hidrografia", "Hydrography"),
    "dossier_section_car_municipality": ("CAR do município", "CAR of the municipality"),
    "dossier_section_car_property": ("CAR do imóvel", "CAR of the property"),
    "dossier_fact_location": (
        "{area} km² e {perimeter} km de perímetro",
        "{area} km² and {perimeter} km of perimeter",
    ),
    "dossier_fact_native": (
        "vegetação nativa em {share} da área mapeada em {year}",
        "native vegetation on {share} of the mapped area in {year}",
    ),
    "dossier_fact_dominant": ("predomina {name} ({share})", "mostly {name} ({share})"),
    "dossier_fact_mean": ("média de {value} {unit}", "mean of {value} {unit}"),
    "dossier_fact_total": ("{name}: {value} {unit}", "{name}: {value} {unit}"),
    "dossier_fact_drainage": (
        "{length} km de rede, {density} km/km², {springs} nascentes",
        "{length} km of network, {density} km/km², {springs} springs",
    ),
    "dossier_fact_car_municipality": (
        "{count} imóveis; os ativos cobrem {share} do município",
        "{count} properties; active ones cover {share} of the municipality",
    ),
    "dossier_fact_car_property": (
        "Reserva Legal: {status} de {balance} ha",
        "Legal Reserve: {status} of {balance} ha",
    ),
    "dossier_fact_car_compliant": (
        "Reserva Legal: atende ao mínimo",
        "Legal Reserve: meets the minimum",
    ),
    "dossier_fact_none": ("sem dados na unidade", "no data in the unit"),
}

_HEMISPHERES: Final[dict[Language, tuple[str, str, str, str]]] = {
    Language.PT_BR: ("L", "O", "N", "S"),
    Language.EN: ("E", "W", "N", "S"),
}


def label(key: str, lang: Language) -> str:
    """Return the text of ``key`` in ``lang``.

    Raises:
        KeyError: If the key is unknown (a typo in the calling code).
    """
    portuguese, english = _LABELS[key]
    return portuguese if lang is Language.PT_BR else english


def hemispheres(lang: Language) -> tuple[str, str, str, str]:
    """Letters for east, west, north and south (``L``/``O`` for leste/oeste in Portuguese)."""
    return _HEMISPHERES[lang]


def format_number(value: float, lang: Language, decimals: int = 1) -> str:
    """Format a number with the separators of ``lang`` (``143.578,9`` or ``143,578.9``)."""
    text = f"{value:,.{decimals}f}"
    if lang is Language.PT_BR:
        text = text.replace(",", "\0").replace(".", ",").replace("\0", ".")
    return text


def format_date(day: date, lang: Language) -> str:
    """Format a date as ``02/12/2026`` (Portuguese) or ``2026-12-02`` (ISO, English)."""
    return day.strftime("%d/%m/%Y") if lang is Language.PT_BR else day.isoformat()


def cite(provenance: Provenance, lang: Language) -> str:
    """Return a one-line citation of a data source in ``lang``.

    Example: ``IBGE - API de Malhas v3, Malha municipal (qualidade maxima),
    acesso em 02/12/2026``.
    """
    version = f" ({provenance.version})" if provenance.version else ""
    accessed = format_date(provenance.accessed_at.date(), lang)
    return (
        f"{provenance.source}, {provenance.dataset}{version}, {label('accessed', lang)} {accessed}"
    )
