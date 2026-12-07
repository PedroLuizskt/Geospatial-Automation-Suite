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
