"""Smoke-check the external services the geosuite v2 roadmap depends on.

Each probe calls one public endpoint planned for an adapter (IBGE, IBAMA, ANA,
SICAR, Source Cooperative and, optionally, Google Earth Engine) and checks that
it answers with the expected kind of content. The report decides how each
adapter phase starts: an endpoint marked ``[ERRO]`` is re-planned before its
phase, and the layer names printed for WFS and ArcGIS services become the
configuration of the corresponding adapter.

The SICAR servers (``*.car.gov.br``) only complete a TLS handshake with
legacy parameters that OpenSSL 3 refuses by default; see
:func:`sicar_tls_context` for the narrow exception made for those hosts.

Usage:
    python scripts/check_endpoints.py
    python scripts/check_endpoints.py --json endpoints_report.json
    python scripts/check_endpoints.py --ee
    python scripts/check_endpoints.py --ee --ee-project <gcp-project-id>

Without ``--ee-project`` the Earth Engine project is read the way ``geosuite``
reads it: the ``GEOSUITE_EE_PROJECT`` environment variable, then the ``.env``
file in the current directory. The exit code is 1 when at least one probe ends
in ``[ERRO]`` and 0 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import ssl
import sys
import time
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any, Literal
from xml.etree.ElementTree import ParseError

import certifi
import defusedxml.ElementTree as SafeET
import httpx

try:
    import geosuite

    GEOSUITE_VERSION = geosuite.__version__
except ImportError:  # pragma: no cover - script used outside an installed checkout
    GEOSUITE_VERSION = "unknown"

Status = Literal["OK", "AVISO", "ERRO"]
Inspector = Callable[[httpx.Response], str]

USER_AGENT = (
    f"geospatial-automation-suite/{GEOSUITE_VERSION} "
    "(+https://github.com/PedroLuizskt/Geospatial-Automation-Suite)"
)
MAX_LISTED = 8

JUIZ_DE_FORA_GEOCODE = "3136702"
MINAS_GERAIS_GEOCODE = "31"
SUDESTE_REGION_ID = "3"
GEOJSON = "formato=application/vnd.geo+json"
XSD_NAMESPACE = "{http://www.w3.org/2001/XMLSchema}"
MAX_ERROR_CHARS = 240

SICAR_HOSTS = "all://*.car.gov.br"
"""httpx mount pattern for every SICAR server (GeoServer and the public consultation)."""
SICAR_REFERENCE_HOST = "geoserver.car.gov.br"


class ContentCheckError(Exception):
    """The endpoint answered, but not with the content an adapter expects."""


@dataclass(frozen=True, slots=True)
class Probe:
    """One HTTP endpoint to check.

    Attributes:
        key: Stable identifier used in the report.
        phase: Roadmap phase whose adapter depends on the endpoint.
        service: Human-readable name of the service.
        url: Full URL requested.
        inspect: Function that validates the response body and returns a summary.
        method: HTTP method used for the request.
    """

    key: str
    phase: int
    service: str
    url: str
    inspect: Inspector
    method: Literal["GET", "HEAD"] = "GET"


@dataclass(frozen=True, slots=True)
class EeTarget:
    """One Earth Engine asset (or asset folder) to check.

    Attributes:
        key: Stable identifier used in the report.
        phase: Roadmap phase whose analysis depends on the asset.
        asset_id: Earth Engine asset ID or folder path.
        list_children: List the folder content instead of reading asset metadata.
    """

    key: str
    phase: int
    asset_id: str
    list_children: bool = False


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """Outcome of a single probe, as printed and written to the JSON report."""

    key: str
    phase: int
    service: str
    target: str
    status: Status
    http_status: int | None
    elapsed_s: float
    detail: str


# ---------------------------------------------------------------------------
# Inspectors: pure functions over an HTTP response
# ---------------------------------------------------------------------------
def _fold(text: str) -> str:
    """Return ``text`` casefolded and without diacritics, for name matching."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold().strip()


def _summarize(names: Sequence[str]) -> str:
    """Join up to ``MAX_LISTED`` names and count the rest."""
    shown = ", ".join(names[:MAX_LISTED])
    hidden = len(names) - MAX_LISTED
    return f"{shown} (+{hidden})" if hidden > 0 else shown


def _local_name(tag: str) -> str:
    """Strip the XML namespace from an element tag."""
    return tag.rsplit("}", 1)[-1]


def _ogc_exception(content: bytes) -> str | None:
    """Return the message of an OGC exception report, or ``None`` for any other body.

    GeoServer answers bad requests with ``ows:ExceptionReport`` (WFS 1.1/2.0) or
    ``ServiceExceptionReport`` (WFS 1.0), sometimes with HTTP 200.
    """
    try:
        root = SafeET.fromstring(content)
    except ParseError:
        return None
    if "Exception" not in _local_name(root.tag):
        return None
    texts = [
        " ".join(element.text.split())
        for element in root.iter()
        if element.text and _local_name(element.tag) in {"ExceptionText", "ServiceException"}
    ]
    message = " ".join(text for text in texts if text) or _local_name(root.tag)
    return message[:MAX_ERROR_CHARS]


def _municipality_uf(record: dict[str, Any]) -> str:
    """Extract the state acronym from an IBGE Localidades municipality record.

    IBGE keeps the legacy ``microrregiao`` chain, but newer municipalities only
    carry the ``regiao-imediata`` chain, so both paths are tried.
    """
    try:
        return str(record["microrregiao"]["mesorregiao"]["UF"]["sigla"])
    except (KeyError, TypeError):
        return str(record["regiao-imediata"]["regiao-intermediaria"]["UF"]["sigla"])


def inspect_reachable(response: httpx.Response) -> str:
    """Accept any successful response and describe its size and type."""
    content_type = response.headers.get("content-type", "unknown type")
    return f"reachable, {len(response.content)} bytes, {content_type}"


def inspect_geojson(response: httpx.Response) -> str:
    """Validate a GeoJSON FeatureCollection with at least one feature."""
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection":
        found = payload.get("type") if isinstance(payload, dict) else type(payload).__name__
        raise ContentCheckError(f"expected a GeoJSON FeatureCollection, got {found!r}")
    features = payload.get("features") or []
    if not features:
        raise ContentCheckError("FeatureCollection has no features")
    geometry_types = sorted({str(f.get("geometry", {}).get("type")) for f in features})
    return f"{len(features)} feature(s), geometry {', '.join(geometry_types)}"


def inspect_ibge_municipality(response: httpx.Response) -> str:
    """Validate a single IBGE Localidades municipality record."""
    record = response.json()
    if not isinstance(record, dict) or "nome" not in record:
        raise ContentCheckError("response is not a municipality record")
    return f"{record['nome']}/{_municipality_uf(record)} (id {record.get('id')})"


def inspect_ibge_municipality_list(response: httpx.Response) -> str:
    """Count municipalities and the names shared by more than one state."""
    records = response.json()
    if not isinstance(records, list) or not records:
        raise ContentCheckError("expected a non-empty list of municipalities")
    states_by_name: dict[str, set[str]] = defaultdict(set)
    display_name: dict[str, str] = {}
    for record in records:
        folded = _fold(record["nome"])
        states_by_name[folded].add(_municipality_uf(record))
        display_name.setdefault(folded, record["nome"])
    shared = {name: ufs for name, ufs in states_by_name.items() if len(ufs) > 1}
    summary = f"{len(records)} municipalities, {len(shared)} names repeat across states"
    if not shared:
        return summary
    worst = max(shared, key=lambda name: (len(shared[name]), name))
    return f"{summary} (e.g. {display_name[worst]}: {', '.join(sorted(shared[worst]))})"


def wfs_feature_types(*keywords: str) -> Inspector:
    """Build an inspector that lists WFS feature types matching ``keywords``.

    Args:
        *keywords: Case-insensitive substrings searched in the layer names.

    Returns:
        An inspector for a WFS ``GetCapabilities`` response.
    """
    folded_keywords = tuple(_fold(keyword) for keyword in keywords)

    def inspect(response: httpx.Response) -> str:
        exception = _ogc_exception(response.content)
        if exception is not None:
            raise ContentCheckError(exception)
        root = SafeET.fromstring(response.content)
        names: list[str] = []
        for element in root.iter():
            if _local_name(element.tag) != "FeatureType":
                continue
            for child in element:
                if _local_name(child.tag) == "Name" and child.text:
                    names.append(child.text.strip())
        if not names:
            raise ContentCheckError("capabilities document lists no FeatureType")
        matching = sorted(n for n in names if any(k in _fold(n) for k in folded_keywords))
        listed = _summarize(matching) if matching else "none"
        return f"{len(names)} layers; matching {'/'.join(keywords)}: {listed}"

    return inspect


def _arcgis_payload(response: httpx.Response) -> dict[str, Any]:
    """Decode an ArcGIS REST JSON body, which reports errors with HTTP 200."""
    payload = response.json()
    if not isinstance(payload, dict):
        raise ContentCheckError("ArcGIS response is not a JSON object")
    if "error" in payload:
        error = payload["error"]
        raise ContentCheckError(f"ArcGIS error {error.get('code')}: {error.get('message')}")
    return payload


def inspect_arcgis_layers(response: httpx.Response) -> str:
    """List the layers of an ArcGIS MapServer or FeatureServer."""
    layers = _arcgis_payload(response).get("layers") or []
    if not layers:
        raise ContentCheckError("service lists no layers")
    names = [f"{layer.get('id')}:{layer.get('name')}" for layer in layers]
    return f"{len(layers)} layer(s): {_summarize(names)}"


def inspect_arcgis_layer(response: httpx.Response) -> str:
    """Describe a single ArcGIS layer (name, geometry and page size)."""
    payload = _arcgis_payload(response)
    if "name" not in payload:
        raise ContentCheckError("layer description has no name")
    return (
        f"{payload['name']} ({payload.get('geometryType', 'no geometry')}, "
        f"maxRecordCount={payload.get('maxRecordCount', 'n/a')})"
    )


def arcgis_services(keyword: str) -> Inspector:
    """Build an inspector that lists ArcGIS folder services containing ``keyword``."""

    def inspect(response: httpx.Response) -> str:
        services = _arcgis_payload(response).get("services") or []
        names = sorted(
            f"{service.get('name')} ({service.get('type')})"
            for service in services
            if keyword.casefold() in str(service.get("name", "")).casefold()
        )
        if not names:
            raise ContentCheckError(f"no service name contains {keyword!r}")
        return f"{len(names)} service(s) with {keyword!r}: {_summarize(names)}"

    return inspect


def inspect_wfs_schema(response: httpx.Response) -> str:
    """List the attributes of a WFS ``DescribeFeatureType`` response.

    The geometry attribute (a GML property type) is reported apart because its
    name changes between services (``geo_area_imovel`` on SICAR, ``the_geom``
    on most GeoServers) and the adapters must reference it by name.
    """
    exception = _ogc_exception(response.content)
    if exception is not None:
        raise ContentCheckError(exception)
    root = SafeET.fromstring(response.content)
    if root.tag != f"{XSD_NAMESPACE}schema":
        raise ContentCheckError(f"expected an XML Schema, got <{_local_name(root.tag)}>")
    attributes = [
        element
        for sequence in root.iter(f"{XSD_NAMESPACE}sequence")
        for element in sequence
        if element.tag == f"{XSD_NAMESPACE}element" and element.get("name")
    ]
    if not attributes:
        raise ContentCheckError("the schema declares no attributes")
    names = [str(element.get("name")) for element in attributes]
    geometry = [
        str(element.get("name"))
        for element in attributes
        if str(element.get("type", "")).startswith("gml:")
    ]
    return (
        f"{len(names)} attribute(s): {', '.join(names)}; geometry: {', '.join(geometry) or 'none'}"
    )


# ---------------------------------------------------------------------------
# Probe catalog
# ---------------------------------------------------------------------------
IBGE_API = "https://servicodados.ibge.gov.br/api"

HTTP_PROBES: tuple[Probe, ...] = (
    Probe(
        key="ibge_localidades_municipality",
        phase=3,
        service="IBGE Localidades v1",
        url=f"{IBGE_API}/v1/localidades/municipios/{JUIZ_DE_FORA_GEOCODE}",
        inspect=inspect_ibge_municipality,
    ),
    Probe(
        key="ibge_localidades_all_municipalities",
        phase=3,
        service="IBGE Localidades v1",
        url=f"{IBGE_API}/v1/localidades/municipios",
        inspect=inspect_ibge_municipality_list,
    ),
    Probe(
        key="ibge_malhas_v3_municipality",
        phase=3,
        service="IBGE Malhas v3",
        url=f"{IBGE_API}/v3/malhas/municipios/{JUIZ_DE_FORA_GEOCODE}?{GEOJSON}",
        inspect=inspect_geojson,
    ),
    Probe(
        key="ibge_malhas_v3_state",
        phase=3,
        service="IBGE Malhas v3",
        url=f"{IBGE_API}/v3/malhas/estados/{MINAS_GERAIS_GEOCODE}?{GEOJSON}",
        inspect=inspect_geojson,
    ),
    Probe(
        key="ibge_malhas_v3_region",
        phase=3,
        service="IBGE Malhas v3",
        url=f"{IBGE_API}/v3/malhas/regioes/{SUDESTE_REGION_ID}?{GEOJSON}",
        inspect=inspect_geojson,
    ),
    Probe(
        key="ibge_malhas_v4_municipality",
        phase=3,
        service="IBGE Malhas v4",
        url=f"{IBGE_API}/v4/malhas/municipios/{JUIZ_DE_FORA_GEOCODE}?{GEOJSON}",
        inspect=inspect_geojson,
    ),
    Probe(
        key="ibge_geoserver_cren_wfs",
        phase=7,
        service="IBGE GeoServer WFS (CREN)",
        url=(
            "https://geoservicos.ibge.gov.br/geoserver/CREN/wfs"
            "?service=WFS&version=2.0.0&request=GetCapabilities"
        ),
        inspect=wfs_feature_types("veget", "pd_", "geomorf", "bioma", "solo"),
    ),
    Probe(
        key="ibama_ibge_vegetation_layer",
        phase=7,
        service="IBAMA ArcGIS FeatureServer",
        url=(
            "https://pamgia.ibama.gov.br/server/rest/services/BasesSincronizadas/"
            "lim_bc_vegetacao_ibge_a/FeatureServer/0?f=pjson"
        ),
        inspect=inspect_arcgis_layer,
    ),
    Probe(
        key="ana_bho_2017_50k_drainage",
        phase=7,
        service="ANA SNIRH ArcGIS (BHO 50k)",
        url=(
            "https://portal1.snirh.gov.br/arcgis/rest/services/SPR/"
            "BHO2017_50K_TRECHODRENAGEM/MapServer/layers?f=pjson"
        ),
        inspect=inspect_arcgis_layers,
    ),
    Probe(
        key="ana_spr_bho_services",
        phase=7,
        service="ANA SNIRH ArcGIS (SPR folder)",
        url="https://portal1.snirh.gov.br/arcgis/rest/services/SPR?f=pjson",
        inspect=arcgis_services("BHO"),
    ),
    # SICAR property perimeters: one layer per UF (sicar:sicar_imoveis_<uf>). The
    # workspace path is required: the global /geoserver/ows lists no layer at all.
    Probe(
        key="sicar_geoserver_wfs",
        phase=8,
        service="SICAR GeoServer WFS (perimeters)",
        url=(
            "https://geoserver.car.gov.br/geoserver/sicar/ows"
            "?service=WFS&version=2.0.0&request=GetCapabilities"
        ),
        inspect=wfs_feature_types("sicar_imoveis"),
    ),
    Probe(
        key="sicar_property_schema",
        phase=8,
        service="SICAR GeoServer WFS (perimeters)",
        url=(
            "https://geoserver.car.gov.br/geoserver/sicar/ows?service=WFS&version=1.1.0"
            "&request=DescribeFeatureType&typeName=sicar:sicar_imoveis_mg"
        ),
        inspect=inspect_wfs_schema,
    ),
    # The public consultation moved to consulta.car.gov.br on 2026-05-06; the old
    # consultapublica.car.gov.br host (state zips behind a captcha) stopped resolving.
    Probe(
        key="sicar_consulta_portal",
        phase=8,
        service="SICAR consulta publica (2026)",
        url="https://consulta.car.gov.br/",
        inspect=inspect_reachable,
    ),
    Probe(
        key="sicar_consulta_themes_wfs",
        phase=8,
        service="SICAR consulta publica WFS (themes)",
        url=(
            "https://consulta.car.gov.br/geoserver/consulta_publica/ows"
            "?service=WFS&version=2.0.0&request=GetCapabilities"
        ),
        inspect=wfs_feature_types("arl_", "app_", "vegetacao_nativa", "area_consolidada"),
    ),
    Probe(
        key="sicar_consulta_theme_schema",
        phase=8,
        service="SICAR consulta publica WFS (themes)",
        url=(
            "https://consulta.car.gov.br/geoserver/ows?service=WFS&version=1.0.0"
            "&request=DescribeFeatureType&typeName=consulta_publica:arl_proposta"
        ),
        inspect=inspect_wfs_schema,
    ),
    Probe(
        key="source_coop_car_area_imovel",
        phase=8,
        service="Source Cooperative (CAR GeoParquet)",
        url="https://source.coop/tristangruppwri/cadastral/brazil-car-area-imovel",
        inspect=inspect_reachable,
    ),
)

EE_TARGETS: tuple[EeTarget, ...] = (
    EeTarget("ee_mapbiomas_lulc_folder", 5, "projects/mapbiomas-public/assets/brazil/lulc", True),
    EeTarget("ee_mapbiomas_lulc_c10", 5, "projects/mapbiomas-public/assets/brazil/lulc/v1"),
    EeTarget("ee_mapbiomas_soil_folder", 6, "projects/mapbiomas-public/assets/brazil/soil", True),
    EeTarget(
        "ee_mapbiomas_soil_c21_legacy",
        6,
        "projects/mapbiomas-public/assets/brazil/soil/collection2_1/"
        "mapbiomas_brazil_collection21_soil_carbon_v2",
    ),
    EeTarget("ee_chirps_daily", 6, "UCSB-CHG/CHIRPS/DAILY"),
    EeTarget("ee_modis_lst_8day", 6, "MODIS/061/MOD11A2"),
    EeTarget("ee_nasadem", 6, "NASA/NASADEM_HGT/001"),
    EeTarget("ee_openlandmap_texture", 6, "OpenLandMap/SOL/SOL_TEXTURE-CLASS_USDA-TT_M/v02"),
    EeTarget("ee_fao_tpp", 6, "FAO/SOFO/1/TPP"),
    EeTarget("ee_nasa_ornl_forest", 6, "NASA/ORNL/global_forest_classification_2020/V1"),
    EeTarget("ee_sentinel2_sr", 6, "COPERNICUS/S2_SR_HARMONIZED"),
    EeTarget("ee_cloud_score_plus", 6, "GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED"),
    EeTarget("ee_landsat9_l2", 6, "LANDSAT/LC09/C02/T1_L2"),
)


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------
def sicar_tls_context() -> ssl.SSLContext:
    """Build the TLS context used only for the SICAR servers (``*.car.gov.br``).

    Their Java/Tomcat stack negotiates TLS 1.2 with RSA key exchange or small
    Diffie-Hellman parameters. Python's default context refuses both (OpenSSL 3
    security level 2), and the handshake ends in ``SSLV3_ALERT_HANDSHAKE_FAILURE``.
    This context accepts them by lowering the security level to 1 and pinning
    TLS 1.2, the same profile the SICAR client library uses. Certificate chain
    and hostname verification stay on, against the CA bundle httpx uses by
    default (certifi).

    Returns:
        A verifying client context for TLS 1.2 with the OpenSSL default ciphers
        at security level 1.
    """
    context = ssl.create_default_context(cafile=certifi.where())
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers("DEFAULT@SECLEVEL=1")
    return context


def sicar_proxy() -> str | None:
    """Return the proxy the SICAR transport must use, read like httpx reads it.

    A transport mounted explicitly does not inherit the client's environment
    proxy, so it is looked up here: ``HTTPS_PROXY`` or ``ALL_PROXY``, unless
    ``NO_PROXY`` excludes the SICAR hosts.

    Returns:
        The proxy URL, or ``None`` for a direct connection.
    """
    if _no_proxy_matches(SICAR_REFERENCE_HOST):
        return None
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _no_proxy_matches(host: str) -> bool:
    """Tell whether ``NO_PROXY`` (``*``, ``host``, ``.domain`` or ``domain``) covers ``host``."""
    raw = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    for entry in (item.strip().casefold() for item in raw.split(",")):
        if entry == "*":
            return True
        suffix = entry.lstrip("*").lstrip(".")
        if suffix and (host == suffix or host.endswith(f".{suffix}")):
            return True
    return False


def build_client(timeout: float, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """Create the HTTP client shared by all probes.

    Args:
        timeout: Read timeout in seconds (connect timeout is 10 s).
        transport: Transport for every request, used by the tests to avoid the
            network. When given, the SICAR TLS transport is not mounted.

    Returns:
        A client that identifies the project in ``User-Agent``, follows
        redirects and routes ``*.car.gov.br`` through :func:`sicar_tls_context`.
    """
    mounts: dict[str, httpx.BaseTransport | None] | None = None
    if transport is None:
        sicar = httpx.HTTPTransport(verify=sicar_tls_context(), proxy=sicar_proxy())
        mounts = {SICAR_HOSTS: sicar}
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(timeout, connect=10.0),
        follow_redirects=True,
        transport=transport,
        mounts=mounts,
    )


# ---------------------------------------------------------------------------
# Runners
# ---------------------------------------------------------------------------
def _elapsed(start: float) -> float:
    return round(time.perf_counter() - start, 2)


def check_probe(probe: Probe, client: httpx.Client) -> ProbeResult:
    """Run one HTTP probe and classify the outcome.

    Network failures and HTTP errors are ``ERRO``; a successful response whose
    content does not match the expectation is ``AVISO``.

    Args:
        probe: The endpoint to check.
        client: HTTP client shared by all probes.

    Returns:
        The probe result.
    """
    start = time.perf_counter()

    def result(status: Status, http_status: int | None, detail: str) -> ProbeResult:
        return ProbeResult(
            key=probe.key,
            phase=probe.phase,
            service=probe.service,
            target=probe.url,
            status=status,
            http_status=http_status,
            elapsed_s=_elapsed(start),
            detail=detail,
        )

    try:
        response = client.request(probe.method, probe.url)
    except httpx.HTTPError as exc:
        return result("ERRO", None, f"{type(exc).__name__}: {exc}")
    if response.is_error:
        exception = _ogc_exception(response.content)
        suffix = f": {exception}" if exception else ""
        return result("ERRO", response.status_code, f"HTTP {response.status_code}{suffix}")
    try:
        detail = probe.inspect(response)
    except (ContentCheckError, ValueError, KeyError, TypeError, ParseError) as exc:
        return result("AVISO", response.status_code, f"{type(exc).__name__}: {exc}")
    return result("OK", response.status_code, detail)


def run_http_probes(
    probes: Sequence[Probe], client: httpx.Client, max_workers: int = 6
) -> list[ProbeResult]:
    """Run HTTP probes concurrently, keeping the catalog order in the output."""
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        return list(pool.map(lambda probe: check_probe(probe, client), probes))


def _probe_ee_target(ee: ModuleType, target: EeTarget) -> ProbeResult:
    """Read the metadata (or the children) of one Earth Engine asset."""
    start = time.perf_counter()
    try:
        if target.list_children:
            listing: dict[str, Any] = ee.data.listAssets({"parent": target.asset_id})
            children = [
                str(asset.get("id") or asset.get("name")) for asset in listing.get("assets", [])
            ]
            detail = f"{len(children)} child asset(s): {_summarize(children) or 'none'}"
        else:
            asset: dict[str, Any] = ee.data.getAsset(target.asset_id)
            period = ""
            if asset.get("startTime") or asset.get("endTime"):
                first = str(asset.get("startTime", "?"))[:10]
                last = str(asset.get("endTime", "?"))[:10]
                period = f", {first} to {last}"
            detail = f"{asset.get('type', 'UNKNOWN')}{period}"
    except ee.EEException as exc:
        return ProbeResult(
            target.key,
            target.phase,
            "Earth Engine",
            target.asset_id,
            "ERRO",
            None,
            _elapsed(start),
            str(exc),
        )
    return ProbeResult(
        target.key,
        target.phase,
        "Earth Engine",
        target.asset_id,
        "OK",
        None,
        _elapsed(start),
        detail,
    )


def run_ee_probes(project: str | None, targets: Sequence[EeTarget]) -> list[ProbeResult]:
    """Initialize Earth Engine with an explicit Cloud project and probe ``targets``.

    The function never starts an interactive login: when credentials are
    missing it reports the command to run instead.

    Args:
        project: Google Cloud project registered for Earth Engine.
        targets: Assets and folders to check.

    Returns:
        One result for the session plus one per target.
    """

    def session_result(status: Status, detail: str, elapsed: float = 0.0) -> ProbeResult:
        return ProbeResult(
            "ee_session", 5, "Earth Engine", project or "-", status, None, elapsed, detail
        )

    try:
        import ee  # noqa: PLC0415 - optional dependency, imported only with --ee
    except ImportError:
        return [session_result("AVISO", 'earthengine-api not installed: pip install -e ".[ee]"')]
    if not project:
        return [
            session_result(
                "ERRO", "no project: pass --ee-project or set GEOSUITE_EE_PROJECT (or .env)"
            )
        ]

    start = time.perf_counter()
    try:
        ee.Initialize(project=project)
    except Exception as exc:  # auth errors come from google-auth, requests and ee itself
        hint = "run 'earthengine authenticate' once, then retry"
        return [session_result("ERRO", f"{type(exc).__name__}: {exc} ({hint})", _elapsed(start))]
    results = [session_result("OK", f"initialized with project {project}", _elapsed(start))]
    results.extend(_probe_ee_target(ee, target) for target in targets)
    return results


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def format_result(result: ProbeResult) -> str:
    """Render one result as a fixed-width report line."""
    marker = f"[{result.status}]"
    return f"{marker:<8}F{result.phase}  {result.key:<36} {result.elapsed_s:6.2f}s  {result.detail}"


def build_report(results: Sequence[ProbeResult]) -> dict[str, Any]:
    """Assemble the JSON report with run metadata and every result."""
    counts = {
        status: sum(r.status == status for r in results) for status in ("OK", "AVISO", "ERRO")
    }
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "geosuite_version": GEOSUITE_VERSION,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "summary": counts,
        "results": [asdict(result) for result in results],
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Smoke-check the external endpoints used by the geosuite roadmap."
    )
    parser.add_argument("--json", type=Path, help="write the full report to this JSON file")
    parser.add_argument("--timeout", type=float, default=30.0, help="read timeout in seconds")
    parser.add_argument("--workers", type=int, default=6, help="concurrent HTTP probes")
    parser.add_argument("--ee", action="store_true", help="also probe Google Earth Engine assets")
    parser.add_argument(
        "--ee-project",
        help="Earth Engine Cloud project (default: GEOSUITE_EE_PROJECT, environment or .env)",
    )
    return parser.parse_args(argv)


def default_ee_project() -> str | None:
    """Read the Earth Engine project the way ``geosuite`` does.

    Returns:
        ``GEOSUITE_EE_PROJECT`` from the environment or the ``.env`` file in the
        current directory, or ``None``. If the settings are invalid for another
        reason, only the environment variable is considered.
    """
    try:
        from geosuite.config import load_settings  # noqa: PLC0415 - optional at script level
        from geosuite.exceptions import ConfigurationError  # noqa: PLC0415
    except ImportError:  # pragma: no cover - script used outside an installed checkout
        return os.environ.get("GEOSUITE_EE_PROJECT") or None
    try:
        return load_settings().ee_project
    except ConfigurationError:
        return os.environ.get("GEOSUITE_EE_PROJECT", "").strip() or None


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    probes: Sequence[Probe] = HTTP_PROBES,
) -> int:
    """Run every probe, print the report and optionally write it as JSON.

    Args:
        argv: Command-line arguments (defaults to ``sys.argv[1:]``).
        transport: Optional HTTP transport, used by the tests to avoid the network.
        probes: HTTP probes to run.

    Returns:
        Process exit code: 1 if any probe failed with ``ERRO``, else 0.
    """
    args = parse_args(argv)
    started = datetime.now(UTC)
    print(f"Endpoint smoke check | geosuite {GEOSUITE_VERSION} | {started:%Y-%m-%d %H:%M} UTC")
    with build_client(args.timeout, transport) as client:
        results = run_http_probes(probes, client, max_workers=args.workers)
    if args.ee:
        results.extend(run_ee_probes(args.ee_project or default_ee_project(), EE_TARGETS))

    for result in results:
        print(format_result(result))
    report = build_report(results)
    summary = report["summary"]
    print(f"\nSummary: {summary['OK']} OK, {summary['AVISO']} AVISO, {summary['ERRO']} ERRO")

    if args.json is not None:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Report written to {args.json}")
    return 1 if summary["ERRO"] else 0


if __name__ == "__main__":
    sys.exit(main())
