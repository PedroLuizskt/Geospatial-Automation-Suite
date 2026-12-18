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
