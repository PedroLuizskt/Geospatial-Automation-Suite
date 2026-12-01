"""Legal Reserve (Reserva Legal) rules of the Brazilian Forest Code.

Lei 12.651/2012, art. 12, sets the minimum share of a rural property that must
keep native vegetation as Legal Reserve (RL):

* I - in the Legal Amazon: (a) 80% in forest areas, (b) 35% in cerrado areas,
  (c) 20% in general fields (*campos gerais*);
* II - in the rest of the country: 20%.

Paragraph 2 requires that, inside the Legal Amazon, each of those shares is
applied separately to the part of the property under each formation. The
required area is therefore an area-weighted sum, not one percentage picked for
the whole property, which is what the v1 scripts did.

The Legal Amazon is the area defined in Lei Complementar 124/2007, art. 2: the
states of AC, AP, AM, MT, PA, RO, RR and TO, plus Maranhão west of 44 degrees W.

Out of scope here, and documented as such in the reports: the reductions of
art. 12 paragraphs 4 and 5 (ecological-economic zoning and protected areas),
counting APP towards the RL (art. 15) and the transitional rules of
arts. 67 and 68.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from geosuite.core.text import match_key
from geosuite.exceptions import LegalRuleError


class Typology(StrEnum):
    """Vegetation formation that sets the Legal Reserve share in the Legal Amazon."""

    FOREST = "forest"
    CERRADO = "cerrado"
    GENERAL_FIELDS = "general_fields"


class Biome(StrEnum):
    """The six continental biomes mapped by IBGE (1:250,000, 2019)."""

    AMAZONIA = "Amazônia"
    CAATINGA = "Caatinga"
    CERRADO = "Cerrado"
    MATA_ATLANTICA = "Mata Atlântica"
    PAMPA = "Pampa"
    PANTANAL = "Pantanal"

    @classmethod
    def from_name(cls, name: str) -> Biome:
        """Parse a biome name regardless of case, accents and spacing.

        Raises:
            LegalRuleError: If ``name`` is not one of the six biomes.
        """
        key = match_key(name)
        for biome in cls:
            if match_key(biome.value) == key:
                return biome
        raise LegalRuleError(f"Unknown biome {name!r}; expected one of {[b.value for b in cls]}")


LEGAL_AMAZON_FRACTIONS: Final[dict[Typology, float]] = {
    Typology.FOREST: 0.80,
    Typology.CERRADO: 0.35,
    Typology.GENERAL_FIELDS: 0.20,
}
"""Art. 12, I: minimum RL share by formation inside the Legal Amazon."""

DEFAULT_FRACTION: Final = 0.20
"""Art. 12, II: minimum RL share outside the Legal Amazon."""

LEGAL_AMAZON_FULL_STATES: Final = frozenset({"AC", "AP", "AM", "MT", "PA", "RO", "RR", "TO"})
"""States entirely inside the Legal Amazon (LC 124/2007, art. 2)."""

LEGAL_AMAZON_PARTIAL_STATE: Final = "MA"
LEGAL_AMAZON_MA_MERIDIAN_DEG: Final = -44.0
"""Maranhão belongs to the Legal Amazon only west of this meridian."""


def typology_from_biome(biome: Biome) -> Typology:
    """Approximate the vegetation formation from the biome (fallback rule).

    The law refers to the formation (forest, cerrado or general fields), not to
    the biome. Analyses use the IBGE vegetation map when available; this proxy
    reproduces the v1 behavior for when only the biome is known: Amazônia maps
    to forest, Cerrado to cerrado and every other biome to general fields.

    Args:
        biome: Biome of the part of the property being evaluated.

    Returns:
        The formation used to pick the Legal Reserve share.
    """
    if biome is Biome.AMAZONIA:
        return Typology.FOREST
    if biome is Biome.CERRADO:
        return Typology.CERRADO
    return Typology.GENERAL_FIELDS


def required_fraction(typology: Typology | None, *, in_legal_amazon: bool) -> float:
    """Return the minimum Legal Reserve share for one part of a property.

    Args:
        typology: Formation of that part; required inside the Legal Amazon.
        in_legal_amazon: Whether that part lies inside the Legal Amazon.

    Returns:
        The share, between 0.20 and 0.80.

    Raises:
        LegalRuleError: If the part is in the Legal Amazon and has no typology.
    """
    if not in_legal_amazon:
        return DEFAULT_FRACTION
    if typology is None:
        raise LegalRuleError("A typology is required for areas inside the Legal Amazon")
    return LEGAL_AMAZON_FRACTIONS[typology]


@dataclass(frozen=True, slots=True)
class ReserveZone:
    """A part of a property with a single Legal Reserve rule.

    Attributes:
        area_ha: Area of the part in hectares (non-negative).
        in_legal_amazon: Whether the part lies inside the Legal Amazon.
        typology: Vegetation formation; mandatory inside the Legal Amazon.
    """

    area_ha: float
    in_legal_amazon: bool
    typology: Typology | None = None

    def __post_init__(self) -> None:
        """Reject negative, infinite or NaN areas and missing typologies."""
        if not math.isfinite(self.area_ha) or self.area_ha < 0:
            raise LegalRuleError(f"Zone area must be a finite, non-negative number: {self.area_ha}")
        if self.in_legal_amazon and self.typology is None:
            raise LegalRuleError("A typology is required for areas inside the Legal Amazon")

    @property
    def fraction(self) -> float:
        """Minimum Legal Reserve share that applies to this zone."""
        return required_fraction(self.typology, in_legal_amazon=self.in_legal_amazon)

    @property
    def required_ha(self) -> float:
        """Legal Reserve area this zone contributes to the requirement."""
        return self.area_ha * self.fraction


class ReserveStatus(StrEnum):
    """Outcome of comparing the existing reserve with the requirement."""

    SURPLUS = "surplus"
    COMPLIANT = "compliant"
    DEFICIT = "deficit"


@dataclass(frozen=True, slots=True)
class LegalReserveBalance:
    """Existing Legal Reserve versus the minimum required.

    Attributes:
        required_ha: Minimum Legal Reserve area.
        existing_ha: Legal Reserve area declared or mapped on the property.
        balance_ha: ``existing_ha - required_ha`` (negative means deficit).
        status: Surplus, compliant (within the tolerance) or deficit.
    """

    required_ha: float
    existing_ha: float
    balance_ha: float
    status: ReserveStatus


@dataclass(frozen=True, slots=True)
class LegalReserveRequirement:
    """Area-weighted Legal Reserve requirement of a property (art. 12, paragraph 2).

    Attributes:
        zones: The parts of the property, each with its own rule.
    """

    zones: tuple[ReserveZone, ...]

    @property
    def total_ha(self) -> float:
        """Total area of the property covered by the zones."""
        return math.fsum(zone.area_ha for zone in self.zones)

    @property
    def required_ha(self) -> float:
        """Minimum Legal Reserve area, summed zone by zone."""
        return math.fsum(zone.required_ha for zone in self.zones)

    @property
    def effective_fraction(self) -> float:
        """Required area divided by total area: the property's effective share."""
        return self.required_ha / self.total_ha

    def balance(self, existing_ha: float, *, tolerance_ha: float = 0.01) -> LegalReserveBalance:
        """Compare an existing reserve with this requirement.

        Args:
            existing_ha: Legal Reserve area found on the property.
            tolerance_ha: Differences up to this size count as compliant, which
                absorbs rounding in declared areas.

        Returns:
            The balance and its status.

        Raises:
            LegalRuleError: If ``existing_ha`` or ``tolerance_ha`` is negative or not finite.
        """
        for label, value in (("existing_ha", existing_ha), ("tolerance_ha", tolerance_ha)):
            if not math.isfinite(value) or value < 0:
                raise LegalRuleError(f"{label} must be a finite, non-negative number: {value}")
        difference = existing_ha - self.required_ha
        if difference > tolerance_ha:
            status = ReserveStatus.SURPLUS
        elif difference < -tolerance_ha:
            status = ReserveStatus.DEFICIT
        else:
            status = ReserveStatus.COMPLIANT
        return LegalReserveBalance(self.required_ha, existing_ha, difference, status)


def legal_reserve_requirement(zones: Iterable[ReserveZone]) -> LegalReserveRequirement:
    """Compute the Legal Reserve requirement of a property from its zones.

    Args:
        zones: Parts of the property; each one carries its own share.

    Returns:
        The requirement, with the area-weighted total.

    Raises:
        LegalRuleError: If there are no zones or their total area is zero.

    Examples:
        A property in Mato Grosso with 600 ha of forest and 400 ha of cerrado
        must keep 0.80 x 600 + 0.35 x 400 = 620 ha, an effective 62%:

        >>> requirement = legal_reserve_requirement(
        ...     [
        ...         ReserveZone(600.0, in_legal_amazon=True, typology=Typology.FOREST),
        ...         ReserveZone(400.0, in_legal_amazon=True, typology=Typology.CERRADO),
        ...     ]
        ... )
        >>> round(requirement.required_ha, 6), round(requirement.effective_fraction, 6)
        (620.0, 0.62)
    """
    collected = tuple(zones)
    if not collected:
        raise LegalRuleError("At least one zone is required")
    requirement = LegalReserveRequirement(collected)
    if requirement.total_ha <= 0:
        raise LegalRuleError("The zones have no area")
    return requirement
