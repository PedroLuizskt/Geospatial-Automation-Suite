"""Domain model: territorial units, areas of interest, provenance and results.

Domain objects are immutable Pydantic models. They may use :mod:`geosuite.core`
but never adapters, rendering or the CLI.
"""

from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.results import AnalysisResult, ClassArea, ClassAreaTable, ZonalStats
from geosuite.domain.territory import (
    UF,
    CustomArea,
    MacroRegion,
    Municipality,
    Region,
    RuralProperty,
    State,
    TerritorialUnit,
    TerritorialUnitBase,
)

__all__ = [
    "AOI",
    "UF",
    "AnalysisResult",
    "ClassArea",
    "ClassAreaTable",
    "CustomArea",
    "MacroRegion",
    "Municipality",
    "Provenance",
    "Region",
    "RuralProperty",
    "State",
    "TerritorialUnit",
    "TerritorialUnitBase",
    "ZonalStats",
]
