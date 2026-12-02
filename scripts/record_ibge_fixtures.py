"""Record the IBGE responses used as test fixtures, and check the API parameters live.

The unit tests replay these files through respx instead of calling the API, so
they stay fast and offline. This script refreshes them from the real services:

* ``municipios.json``: the records of a fixed set of municipalities, verbatim from
  ``/api/v1/localidades/municipios`` (homonyms such as Bom Jesus and São Domingos,
  apostrophes, a municipality created after 2017 and the Federal District).
* ``malha_municipio_3136702_minima.geojson``: the boundary of Juiz de Fora/MG
  from ``/api/v3/malhas`` at ``qualidade=minima``, the smallest valid payload.
* ``manifest.json``: when and from where each file was recorded, with SHA-256.

It also requests the Juiz de Fora boundary at every ``qualidade`` value, prints
its geodesic area next to the official one and fails when a value is rejected.

Usage:
    python scripts/record_ibge_fixtures.py
    python scripts/record_ibge_fixtures.py --check-only   # do not write files

The exit code is 1 when any request fails or a municipality is missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import httpx

from geosuite import __version__
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.localidades import MUNICIPALITIES_URL
from geosuite.adapters.ibge.malhas import GEOJSON_MEDIA_TYPE, MALHAS_URL, MeshQuality, parse_mesh
from geosuite.core.geometry import area_ha
from geosuite.exceptions import GeoSuiteError

FIXTURES_DIR: Final = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "ibge"
MUNICIPALITIES_FILE: Final = "municipios.json"
MESH_FILE: Final = "malha_municipio_3136702_minima.geojson"
MANIFEST_FILE: Final = "manifest.json"

JUIZ_DE_FORA: Final = "3136702"
JUIZ_DE_FORA_OFFICIAL_HA: Final = 143_574.9  # 1,435.749 km2, IBGE Área territorial 2022
FIXTURE_GEOCODES: Final = (
    3136702,  # Juiz de Fora/MG
    4202537,  # Bom Jesus/SC
    4302303,  # Bom Jesus/RS
    2201903,  # Bom Jesus/PI
    2401701,  # Bom Jesus/RN
    2502201,  # Bom Jesus/PB
    2928950,  # São Domingos/BA
    4216107,  # São Domingos/SC
    2513968,  # São Domingos/PB
    2806800,  # São Domingos/SE
    5219803,  # São Domingos/GO
    1505551,  # Pau D'Arco/PA
    1716307,  # Pau D'Arco/TO
    3545803,  # Santa Bárbara d'Oeste/SP
    3145455,  # Olhos-d'Água/MG
    3121605,  # Diamantina/MG (CAR example of the v1 dossier)
    3109402,  # Buritizeiro/MG
    3110707,  # Cambuquira/MG
    5101837,  # Boa Esperança do Norte/MT (created after 2017: no microrregiao)
    5300108,  # Brasília/DF
    1500206,  # Acará/PA
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record_municipalities(http: HttpClient) -> tuple[bytes, int]:
    """Download the full list and keep the fixture records, verbatim and sorted by id."""
    records: Any = http.get_json(MUNICIPALITIES_URL)
    wanted = set(FIXTURE_GEOCODES)
    subset = sorted((r for r in records if r.get("id") in wanted), key=lambda r: r["id"])
    missing = wanted - {record["id"] for record in subset}
    if missing:
        raise GeoSuiteError(f"Municipalities missing from the IBGE list: {sorted(missing)}")
    text = json.dumps(subset, ensure_ascii=False, indent=2) + "\n"
    return text.encode("utf-8"), len(records)


def mesh_url(quality: MeshQuality) -> httpx.URL:
    """URL of the Juiz de Fora boundary at a given quality."""
    params = {"formato": GEOJSON_MEDIA_TYPE, "qualidade": quality.value}
    return httpx.URL(f"{MALHAS_URL}/municipios/{JUIZ_DE_FORA}", params=params)


def check_mesh_qualities(http: HttpClient) -> tuple[dict[str, Any], bytes | None]:
    """Request the boundary at every quality; return a report and the minima payload."""
    report: dict[str, Any] = {}
    minima: bytes | None = None
    for quality in MeshQuality:
        url = mesh_url(quality)
        try:
            payload = http.get_bytes(str(url))
            geometry = parse_mesh(payload, JUIZ_DE_FORA)
        except GeoSuiteError as exc:
            report[quality.value] = {"ok": False, "error": str(exc)}
            print(f"[ERRO]  qualidade={quality.value}: {exc}")
            continue
        area = area_ha(geometry, "EPSG:4674")
        deviation = (area - JUIZ_DE_FORA_OFFICIAL_HA) / JUIZ_DE_FORA_OFFICIAL_HA
        report[quality.value] = {
            "ok": True,
            "bytes": len(payload),
            "area_ha": round(area, 1),
            "deviation_from_official": round(deviation, 5),
        }
        print(
            f"[OK]    qualidade={quality.value:<13} {len(payload):>9,} bytes  "
            f"area {area:,.1f} ha ({deviation:+.3%} vs official {JUIZ_DE_FORA_OFFICIAL_HA:,.1f})"
        )
        if quality is MeshQuality.MINIMA:
            minima = (
                json.dumps(json.loads(payload), ensure_ascii=False, separators=(",", ":")).encode(
                    "utf-8"
                )
                + b"\n"
            )
    return report, minima


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--out", type=Path, default=FIXTURES_DIR, help="fixture directory")
    parser.add_argument("--check-only", action="store_true", help="check the API, write nothing")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, transport: httpx.BaseTransport | None = None) -> int:
    """Record the fixtures; return the process exit code."""
    args = parse_args(argv)
    started = datetime.now(UTC)
    print(f"IBGE fixture recorder | geosuite {__version__} | {started:%Y-%m-%d %H:%M} UTC")
    with HttpClient(timeout_s=60, retry=RetryPolicy(retries=2), transport=transport) as http:
        try:
            municipalities, total = record_municipalities(http)
        except GeoSuiteError as exc:
            print(f"[ERRO]  {MUNICIPALITIES_FILE}: {exc}")
            return 1
        print(f"[OK]    {MUNICIPALITIES_FILE}: {len(FIXTURE_GEOCODES)} of {total} municipalities")
        report, minima = check_mesh_qualities(http)
    if minima is None or not all(item["ok"] for item in report.values()):
        return 1
    if args.check_only:
        print("[OK]    check only: no file written")
        return 0
    files = {MUNICIPALITIES_FILE: municipalities, MESH_FILE: minima}
    manifest = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "recorded_with": "scripts/record_ibge_fixtures.py",
        "geosuite": __version__,
        "files": {
            MUNICIPALITIES_FILE: {
                "url": MUNICIPALITIES_URL,
                "filter": "records whose id is in FIXTURE_GEOCODES, sorted by id",
                "sha256": _sha256(municipalities),
                "bytes": len(municipalities),
            },
            MESH_FILE: {
                "url": str(mesh_url(MeshQuality.MINIMA)),
                "filter": "re-serialized as compact JSON",
                "sha256": _sha256(minima),
                "bytes": len(minima),
            },
        },
        "mesh_quality_check": report,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (args.out / name).write_bytes(data)
        print(f"[OK]    wrote {args.out / name} ({len(data):,} bytes)")
    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    (args.out / MANIFEST_FILE).write_bytes(manifest_text.encode("utf-8"))  # LF on Windows too
    print(f"[OK]    wrote {args.out / MANIFEST_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
