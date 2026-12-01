"""Provenance: where a piece of data came from, recorded with the data itself.

Every dataset an analysis reads produces one :class:`Provenance`. Reports print
them in the stamp, so the source line is never typed by hand again (v1 printed
"MapBiomas Collection 8 (2024)" for data that Collection 8 does not cover).
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Provenance(BaseModel):
    """Origin of one dataset used in an analysis.

    Attributes:
        source: Publisher or service, e.g. ``"IBGE - API de Malhas v3"``.
        dataset: Dataset name, e.g. ``"Malha municipal"`` or ``"MapBiomas LULC"``.
        version: Edition, collection or reference year, e.g. ``"Coleção 10"``.
        uri: URL or Earth Engine asset ID actually read.
        license: License name or URL, when the publisher states one.
        accessed_at: Timezone-aware moment the data was read (UTC by default).
    """

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    source: str = Field(min_length=1)
    dataset: str = Field(min_length=1)
    uri: str = Field(min_length=1)
    version: str | None = None
    license: str | None = None
    accessed_at: AwareDatetime = Field(default_factory=_utc_now)

    def citation(self) -> str:
        """Return a one-line reference: ``source, dataset (version). URI, accessed YYYY-MM-DD``."""
        version = f" ({self.version})" if self.version else ""
        accessed = self.accessed_at.astimezone(UTC).date().isoformat()
        return f"{self.source}, {self.dataset}{version}. {self.uri}, accessed {accessed}"
