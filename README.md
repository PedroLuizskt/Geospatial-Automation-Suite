# Geospatial Automation Suite

[![CI](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/actions/workflows/ci.yml/badge.svg)](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-3776AB)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)

Automated geospatial characterization of Brazilian territorial units (regions, states, municipalities and CAR rural properties): maps, area tables and technical PDF dossiers built from public APIs and Google Earth Engine.

[Leia em português](README.pt-BR.md)

> **Status: v2 rebuild in progress.** The original pipeline scripts (v1, written during an internship) are being rebuilt as an installable, typed and tested Python package, `geosuite`. The v1 code is frozen in [`legacy/`](legacy/) and its example reports are attached to the [v1.0.0 release](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/releases/tag/v1.0.0). Progress is tracked phase by phase in the roadmap below.

## Why v2

The v1 scripts proved the idea, turning days of manual GIS work into minutes, but each analysis was a standalone script that depended on manually downloaded files and hard-coded local paths. v2 keeps the same products and changes how they are built:

- **API-first data access.** IBGE Localidades and Malhas, IBGE and ANA geoservices, SICAR and Earth Engine collections replace the manual downloads, with an optional local cache.
- **Clean architecture.** A typed domain model (regions, states, municipalities, rural properties and custom areas of interest), analyses that depend only on interfaces, and data adapters at the edges.
- **Correct areas.** Areas are computed in an equal-area projection (SIRGAS 2000 / Brazil Albers) or with `ee.Image.pixelArea()` on Earth Engine, never from nominal pixel sizes.
- **Quality gates.** Ruff, strict mypy, pytest with Earth Engine mocks, and GitHub Actions on Linux and Windows.

## Roadmap

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Audit of v1 and roadmap | Done |
| 1 | Repository foundation: packaging, tooling and CI | Done |
| 2 | Domain model and pure core (CRS, areas, Legal Reserve rules) | Done |
| 3 | Territorial units from the IBGE APIs | Done |
| 4 | Reusable cartographic layout | Done |
| 5 | Earth Engine gateway and MapBiomas land cover | Done |
| 6 | Remaining Earth Engine analyses | Done |
| 7 | Vector analyses via IBGE WFS and ANA services | Done |
| 8 | CAR (SICAR) property and municipal dossiers | Done |
| 9 | Orchestration, integrated dossier and final CLI | Done |
| 10 | Documentation site and v2.0.0 release | Planned |

## Gallery (v1 outputs)

<table>
  <tr>
    <td width="50%"><img src="docs/assets/gallery/legacy_land_cover_mg_1985.png" alt="Land use and land cover of a rural property in Minas Gerais in 1985, from MapBiomas."></td>
    <td width="50%"><img src="docs/assets/gallery/legacy_land_cover_mg_2024.png" alt="Land use and land cover of the same rural property in Minas Gerais in 2024, from MapBiomas."></td>
  </tr>
  <tr>
    <td>Land use and land cover, 1985 (MapBiomas)</td>
    <td>Land use and land cover, 2024 (MapBiomas)</td>
  </tr>
  <tr>
    <td><img src="docs/assets/gallery/legacy_car_property_sc.png" alt="CAR rural property in Santa Catarina with native vegetation, consolidated use, permanent preservation areas and Legal Reserve."></td>
    <td><img src="docs/assets/gallery/legacy_soil_carbon_mt.png" alt="Median soil organic carbon stock from 1985 to 2023 for a rural property in Mato Grosso, from MapBiomas Soil."></td>
  </tr>
  <tr>
    <td>CAR property characterization (APP, Legal Reserve, consolidated use)</td>
    <td>Soil organic carbon, 0-30 cm (MapBiomas Soil)</td>
  </tr>
  <tr>
    <td><img src="docs/assets/gallery/legacy_ndvi_mt.png" alt="Median NDVI for September 2024 over a rural property in Mato Grosso, from Landsat 9."></td>
    <td><img src="docs/assets/gallery/legacy_slope_mt.png" alt="Slope map of a rural property in Mato Grosso, derived from NASADEM."></td>
  </tr>
  <tr>
    <td>NDVI, September 2024 median (Landsat 9)</td>
    <td>Slope (NASADEM)</td>
  </tr>
</table>

The complete PDF reports are attached to the [v1.0.0 release](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/releases/tag/v1.0.0).

## Development (v2)

Requires Python 3.12 or newer.

```bash
git clone https://github.com/PedroLuizskt/Geospatial-Automation-Suite.git
cd Geospatial-Automation-Suite
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pre-commit install
nox                                # lint, type-check and tests
geosuite --version
```

Install the Earth Engine client with `python -m pip install -e ".[dev,ee]"`, and DuckDB for the GeoParquet copy of the CAR with `".[parquet]"` (already part of `dev`). The script `python scripts/check_endpoints.py` smoke-checks the external services the data adapters will use. See [CONTRIBUTING.md](CONTRIBUTING.md) for conventions and quality gates.

## Official boundaries from IBGE

`geosuite aoi` turns a name or code into the official boundary, read from the IBGE APIs (Localidades and Malhas v3) instead of shapefiles kept on disk:

```bash
geosuite aoi municipality "Juiz de Fora" --uf MG -o jf.gpkg   # summary + GeoPackage
geosuite aoi municipality "Bom Jesus"          # homonym in 5 states: lists them, exit code 66
geosuite aoi municipality 3136702 --offline    # IBGE code, local cache only
geosuite aoi state MG -o mg.geojson
geosuite aoi region Sudeste
geosuite aoi legal-amazon -o amazonia_legal.gpkg   # LC 124/2007: 8 states + Maranhão west of 44°W
```

- Names match regardless of accents, case, hyphens and apostrophes ("olhos d agua" finds Olhos-d'Água/MG); a typo gets suggestions.
- Every download goes through a disk cache with a configurable lifetime; `--refresh` downloads again and `--offline` never touches the network.
- Transient failures (timeouts, HTTP 429/5xx) are retried with exponential backoff; final failures print one `[ERRO]` line with a `sysexits` exit code.
- Outputs: `.gpkg`, `.geojson`, `.fgb` or `.shp`, in SIRGAS 2000 (EPSG:4674), with the geodesic area and the source citation in the attribute table; `.kml` and `.kmz` (longitude/latitude, WGS 84) for Google Earth.
- Portuguese aliases: `municipio`, `estado`, `regiao`, `amazonia-legal`.

## Location maps

`geosuite report location` draws the location map of any of those units, in the layout of the v1 maps made for the IEF-MG terms of reference:

```bash
geosuite report location municipality "Juiz de Fora" --uf MG          # outputs/mg-3136702-juiz-de-fora_localizacao.pdf + .png + .json
geosuite report location state PA --paper ief-tr --kmz                # 24 x 17 in sheet, plus the boundary as KMZ
geosuite report location region Sudeste --basemap osm --lang en
geosuite report location legal-amazon --basemap none -o amazonia.pdf
```

- **Measured, not assumed.** The map is drawn in a metric CRS (UTM, or SIRGAS 2000 / Brazil Albers for large areas) and keeps the exact paper size, so the printed scale (`1:N`) is the ground width over the printed width of the frame. The scale bar is measured on the ellipsoid at the map center and the north arrow points to true north, rotated by the meridian convergence.
- **Sheet.** Esri World Imagery or OpenStreetMap basemap (tiles at a zoom chosen for the print resolution, cached on disk; the map is still drawn, with an `[AVISO]`, if the tile server cannot be reached), lat/lon graticule in degrees, minutes and seconds, situation maps (Brazil, and the state for a municipality), statistics, legend and a technical stamp that cites every source.
- **Statistics.** Geodesic area and perimeter on GRS80, area-weighted centroid, extent and share inside the Legal Amazon; the same numbers go to the JSON written next to the PDF.
- **Paper and language.** `--paper a4|a3|a2|a1|ief-tr` (A3 by default; fonts follow the page) and `--lang pt|en`. PDF at 300 dpi with editable text, PNG at 200 dpi.
- **Stamp.** Author and organization come from `GEOSUITE_AUTHOR` and `GEOSUITE_ORGANIZATION` and are left out when not set.
- Portuguese aliases: `geosuite relatorio localizacao municipio|estado|regiao|amazonia-legal`.

## Land use and land cover (MapBiomas)

`geosuite report land-cover` measures land use and land cover of any unit in any set of years of MapBiomas Brasil Collection 11 (1985-2025, 30 m) on Google Earth Engine, and draws one map per year plus a multitemporal summary:

```bash
earthengine authenticate                                               # once per machine
geosuite report land-cover municipality "Juiz de Fora" --uf MG        # 1985, 1995, 2005, 2015, 2025 + summary
geosuite report land-cover state MG --paper a2                        # the same for the whole state
geosuite report land-cover municipality 3136702 --years 2000-2025:5 --no-maps --lang en
geosuite report land-cover region Norte --years last --basemap none
```

- **Versioned data.** A catalog pins each edition to its Earth Engine asset, bands, legend (33 classes, official names and colors) and license (CC BY 4.0). The stamp, the JSON and the CSV name the edition, so every number can be traced to the collection it came from.
- **True areas, on the server.** `ee.Image.pixelArea()` is summed by class with `ee.Reducer.sum().group()` in the native projection of the image, so each pixel counts with its area on the ellipsoid. The v1 script multiplied pixel counts by a fixed 0.09 ha, about 6% too much in Minas Gerais. Changes between the first and last year come from the same reduction on `from * 1000 + to`.
- **Whole states.** Large units are cut by a grid into parts of at most 60 million pixels and batches of years; a request that Earth Engine abandons is retried with half the years, then in quarters. Every request is cached on disk and never expires (an edition does not change), so an interrupted run resumes where it stopped and `--offline` redraws a report without credentials.
- **Pages.** One map per year: the classified image is requested at print resolution on the grid of the map frame (`ee.data.computePixels`), drawn over the basemap, with the classes and their areas, the level-1 shares, native vegetation and the area changed since the first year. A summary page has the level-1 shares per year, the net change per class, the area of the largest classes, the main transitions and notes on how the areas were measured.
- **Files.** PDF with every page (300 dpi), one PNG per page, JSON with the areas and transitions, and CSV with the hectares of each class in each year. The PDF stores a basemap repeated on every page only once, and photos as JPEG (the classified image stays lossless), so a five-year report of a whole state is about 5 MB instead of 78 MB.
- **Credentials.** `GEOSUITE_EE_PROJECT` (environment or `.env`) names the Google Cloud project registered for Earth Engine, and the session uses the credentials saved by `earthengine authenticate`. On servers and CI, `GEOSUITE_EE_SERVICE_ACCOUNT_KEY` points to a service-account JSON key instead.
- **Parity with MapBiomas.** `scripts/record_mapbiomas_fixtures.py` records the official statistics of Juiz de Fora and Minas Gerais and the same areas measured by `geosuite`; `tests/parity` checks that they agree within 3% per class (or 0.1% of the unit for small classes).
- Portuguese aliases: `geosuite relatorio uso-solo municipio|estado|regiao|amazonia-legal`.

MapBiomas data: Projeto MapBiomas, Coleção 11 da Série Anual de Mapas de Cobertura e Uso da Terra do Brasil, [brasil.mapbiomas.org](https://brasil.mapbiomas.org), CC BY 4.0.

## Raster themes on Earth Engine

Nine more reports measure a raster theme over any unit and draw a map page and a summary page, from the same command shape:

```bash
geosuite report slope municipality "Juiz de Fora" --uf MG             # EMBRAPA relief classes, NASADEM
geosuite report soil-texture state MG                                 # textural group 0-30 cm, MapBiomas Solo C3
geosuite report soil-carbon municipality 3136702 --period 1985,2005,2024 # stock map (2024) and series
geosuite report precipitation state MG --period 1991-2020             # CHIRPS v3 normal, monthly and yearly
geosuite report surface-temperature region Nordeste                   # MODIS daytime LST, 2013-2022
geosuite report ndvi municipality "Juiz de Fora" --uf MG --period 2025 # Sentinel-2, clearest month of 2025
geosuite report evi state MG --period 2025-08
geosuite report forest-type legal-amazon                              # primary and secondary forests, 2020
geosuite report tree-proximate-people state MG                        # FAO people near trees, 2019
```

| Theme | Data (Earth Engine) | Map classes | Summary |
| --- | --- | --- | --- |
| `slope` | NASADEM (30 m) | 6 EMBRAPA relief classes, in percent | class shares, slope distribution, elevation |
| `soil-texture` | MapBiomas Solo Collection 3 (30 m) | SiBCS textural group, 0-30 cm | class shares |
| `soil-carbon` | MapBiomas Solo Collection 3 (30 m, 1985-2024) | 9 stock classes (t/ha), last year | class shares, mean stock per year, total stock |
| `precipitation` | CHIRPS v3 pentads (0.05°) | mean yearly total, 10 classes | monthly climatology, total of each year |
| `surface-temperature` | MODIS MOD11A2 v6.1 (1 km, up to 2022) | mean daytime LST, 9 classes | monthly climatology, mean of each year |
| `ndvi`, `evi` | Sentinel-2 L2A harmonized + Cloud Score+ (10 m) | median of the clear pixels of a month | class shares, scenes per month |
| `forest-type` | NASA/ORNL 2020 forest classification (30 m) | primary, young and old secondary forest | class shares |
| `tree-proximate-people` | FAO TPP 2019 (100 m) | people per hectare in or within 1 km of farmland with 10% tree cover or more | class shares, four totals |

- **Recipes, not scripts.** Each theme describes the image it needs as data (`geosuite.domain.layers`: a stored band, a slope, a collection reduced per year or month, a Sentinel-2 composite, classes or bins of any of them); the Earth Engine adapter compiles it, and its canonical JSON is the cache key. Assets named by depth or year (`pick`) are looked up once, whether the publisher stores an image, a collection or a folder.
- **Statistics from area histograms.** For a continuous theme the server returns the area of the unit in each value bin (`ee.Reducer.sum().group()` over `ee.Image.pixelArea()`), so class areas, quantiles, mean and extremes are all weighted by the true pixel area and exact to the bin width; parts of a state simply add up. Totals (carbon stock, people) and series (rain per year and month) come from sums of value times area per band.
- **Corrections over v1.** Slope uses the six EMBRAPA classes in percent (v1 used five, cut in degrees, and never ran: `os` was not imported); soil carbon moves to Collection 3; rainfall and temperature come from documented collections instead of local rasters; NDVI uses surface reflectance with Cloud Score+ instead of Landsat 9 top-of-atmosphere, and the month comes from a scene survey printed in the report.
- **Periods.** `--period` takes the years of a series (`1985,2005,2024`), a range of whole years for a climate normal (`1991-2020`; defaults: the last 30 complete years of rain and 2013-2022 of temperature, because Terra's overpass drifted from about 10:30 toward 9:00 after 2022 and cools later daytime temperatures) or a month (`2025-08`; a year alone picks its clearest month). Themes without a period reject it.
- **Whole states.** Requests are split like land cover; slopes and composites count as heavier work, and Sentinel-2 statistics of states use pixels of about 100 m. Results are cached and never expire.
- **Files.** PDF (map and summary), one PNG per page, the measurements as JSON and the area and share of each class as CSV.
- Portuguese aliases: `declividade`, `textura-solo`, `carbono-solo`, `precipitacao`, `temperatura-superficie`, `tipologia-florestal` and `pessoas-arvores`, with `municipio|estado|regiao|amazonia-legal`.

`tests/earthengine` measures every theme over a small sample of Juiz de Fora on the real Earth Engine (`pytest tests/earthengine --run-ee -v`). Offline, the same analysis runs on the demo world of `geosuite.testing.demo`:

```python
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain import AOI, UF, Municipality
from geosuite.domain.catalog import get_theme
from geosuite.testing.demo import demo_gateway

aoi = AOI(
    unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
    geometry=box(-43.60, -21.90, -43.20, -21.60),
)
gateway = demo_gateway(aoi.area_ha() * 10_000)  # EarthEngineClient on the real thing
result = ThemeAnalysis(gateway, get_theme("slope")).run(aoi)
dominant = result.dominant()
assert dominant is not None and dominant.label == "Undulating (8-20%)"
slope = result.statistic("slope")
assert slope is not None and 10 < slope.median < 20  # area-weighted, from the histogram
```

## Vector themes from IBGE and ANA

Five reports read vector maps straight from the official feature services, with no file to download by hand, and draw a map page and a summary page:

```bash
geosuite report soils municipality "Juiz de Fora" --uf MG       # soil orders, IBGE BDiA 1:250,000
geosuite report geomorphology state MG                          # relief units and landforms
geosuite report vegetation municipality 3136702 --lang en       # vegetation types and land uses, 2017
geosuite report biomes state MG                                 # biome limits 1:250,000
geosuite report hydrography municipality "Juiz de Fora" --uf MG # ANA BHO 2017: rivers and springs
geosuite report hydrography state MG --network 50k              # courses draining 50 km² or more
```

| Theme | Service and layer | Map classes | Summary |
| --- | --- | --- | --- |
| `soils` | IBGE WFS `CREN:PD_ORDEM` (BDiA, 1:250,000) | SiBCS soil order | class shares and areas |
| `geomorphology` | IBGE WFS `CREN:Geomorfologia_area_Brasil` | geomorphological unit | shares of units and of landforms (`categoria`) |
| `vegetation` | IBGE WFS `CREN:vegetacao_area_brasil` (2017) | dominant class of the composite legend | shares of classes and of the original vegetation |
| `biomes` | IBGE WFS `CREN:lm_bioma_250` (read whole, once) | biome | class shares |
| `hydrography` | ANA ArcGIS `BHO2017_5K` (courses draining at least 5 km²) or `BHO2017_50K` (at least 50 km²) stretches | Strahler order of each stretch, springs | length by order, longest rivers, length and spring densities |

- **Feature services, not files.** WFS 2.0 `GetFeature` with a box in SIRGAS 2000 (`bbox=...,EPSG:4674`), only the attributes the theme needs, paged with `count`/`startIndex`; ArcGIS `query` with an envelope, paged with `resultOffset` while the server reports `exceededTransferLimit`. Every page is checked (an OGC `ExceptionReport` or an ArcGIS `error` answered with HTTP 200 is an error, never data), cached gzip-compressed and never expires: a published edition does not change, and `--refresh` reads it again.
- **Cut and measured locally.** Polygons are repaired when invalid and cut by the unit with the vectorized operations of shapely 2 (features strictly inside are kept whole). Areas are planar in SIRGAS 2000 / Brazil Albers (EPSG:10857), the projection of the IBGE official areas; lengths are geodesic.
- **Classes from the data.** Class names are those IBGE publishes (in Portuguese, also in English reports). Colors follow the class (SiBCS orders, vegetation formations, water in blue); the map draws up to 12 classes and groups the smaller ones as other classes, while the tables, CSV and GeoPackage keep every class.
- **Drainage.** The ANA serves two networks derived from the multiscale BHO 2017: 5k keeps the watercourses draining at least 5 km², 50k those draining at least 50 km², and both keep every federal stretch. Units up to 20,000 km² read the 5k network, larger ones the 50k network, generalized on the server to about 100 m (`--network` overrides the choice). The length of a stretch inside the unit is its ANA length (`NUCOMPTREC`) times the share of its line inside; a spring is the upstream end of a stretch no other stretch flows into (`NUTRJUS`), counted when it lies inside the unit, so it is a head of the network read, not every spring on the ground. Without the smaller streams, drainage density and springs stay below those of a full 1:50,000 hydrography: they compare units read with the same network and are not classified by the Villela and Mattos (1975) ranges, made for complete networks. Juiz de Fora, for instance, has 825 km of 5k stretches, 0.57 km/km² and 77 springs.
- **Files.** PDF (map and summary), one PNG per page, the result as JSON, the area of each class (the length of each order) as CSV, and the pieces cut to the unit as a GeoPackage (`classes`, or `stretches` and `springs`).
- **Units.** Municipalities and states. The first report of a state downloads thousands of features (hundreds of megabytes for geomorphology and vegetation of Minas Gerais), page by page; later ones read the cache.
- Portuguese aliases: `solos`, `geomorfologia`, `vegetacao`, `biomas` and `hidrografia`, with `municipio|estado`.

**Differences from v1.** They come from the change of source and scale, not from the method:

| Theme | v1 | v2 | Expected difference |
| --- | --- | --- | --- |
| Soils | `Solos_5000.shp`, 1:5,000,000, field `DSC_COMPO1` | BDiA 1:250,000, soil order | the main one: at 1:5,000,000 a municipality falls in one or two map units named by soil associations; at 1:250,000 the smallest mappable polygon is about 400 times smaller in area, so the same unit shows more orders, small ones appear and the shares change |
| Vegetation, geomorphology | shapefiles of the same 1:250,000 mapping, downloaded by hand and edited (`*_corrigido`) | the 2017 edition from the WFS, unedited | small, at the edges of polygons that were corrected by hand |
| Biomes | `Biomas_Brasil_IBGE.shp` | `lm_bioma_250` (1:250,000) | small, along biome limits |
| Hydrography | BHO rivers and the `Início do Curso D´água` drainage points | BHO 2017 stretches (5k or 50k); springs from the network topology | v2 counts only the heads of watercourses draining at least 5 km² (50 km² in large units), so lengths, densities and springs depend on that threshold and compare between units read with the same network |

`tests/integration/test_vector_sources_live.py` reads every layer over a small box of Juiz de Fora and measures the soils and the drainage of the whole municipality on the real servers (`pytest tests/integration/test_vector_sources_live.py --run-integration -v`). Offline, the same analyses run on the demo world of `geosuite.testing.vector_demo`:

```python
from shapely.geometry import box

from geosuite.analyses.drainage import DrainageAnalysis
from geosuite.analyses.vectors import VectorThemeAnalysis
from geosuite.domain import AOI, UF, Municipality
from geosuite.domain.vector_themes.drainage import HYDROGRAPHY
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.testing.vector_demo import demo_features

aoi = AOI(
    unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
    geometry=box(-43.60, -21.90, -43.20, -21.60),
)
service = demo_features(aoi.geometry.bounds)  # FeatureClient on the real servers
soils = VectorThemeAnalysis(service, SOILS).run(aoi).result
dominant = soils.dominant()
assert dominant is not None and dominant.label == "Latossolo"
assert abs(soils.mapped_share - 1) < 0.001  # areas in Brazil Albers, clipped to the unit
drainage = DrainageAnalysis(service, HYDROGRAPHY).run(aoi).result
assert drainage.network == "5k" and drainage.springs == 6
```

## CAR properties and municipal dossiers

Two reports read the Rural Environmental Registry (CAR) from the SICAR web services, with no CSV, GeoPackage or shapefile exported by hand:

```bash
geosuite report car property MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2     # one property, from its code
geosuite report car property MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2 \
    --zip MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2_Feições.zip           # offline, from the portal zip
geosuite report car municipality Buritizeiro --uf MG                           # every registration of a municipality
geosuite report car municipality 3109402 --source parquet --lang en            # from the GeoParquet copy
```

| Report | Sources | Map | Summary |
| --- | --- | --- | --- |
| `property` | perimeter: SICAR GeoServer `sicar:sicar_imoveis_<uf>`; declared themes: public consultation WFS (`consulta_publica`, 51 layers); biomes: IBGE `CREN:lm_bioma_250` | the declared themes over the basemap: native vegetation, consolidated area, water, APP and APP to restore filled; Legal Reserve, restricted use, easements and relief hatched over them | general table of areas, every declared theme with its measured and declared area, Legal Reserve balance by biome and Legal Amazon |
| `municipality` | SICAR GeoServer filtered by `cod_municipio_ibge` (or the GeoParquet copy by the prefix of the CAR code); IBGE boundary | perimeters by status, active ones on top | counts and declared areas by status, type, size class (fiscal modules) and condition; largest properties; how much of the municipality the active properties cover, overlaps counted once |

- **Access ([ADR 0001](docs/adr/0001-sicar-access.md)).** The SICAR GeoServer negotiates only TLS 1.2 with static RSA key exchange, which Python's default cipher list leaves out, so the HTTP client mounts a transport for `https://geoserver.car.gov.br` alone whose context appends `RSA+AESGCM` to Python's list; the certificate and the host name are still verified, and every other host keeps the defaults. A property is one `CQL_FILTER=cod_imovel='<code>'` request; a municipality is read by its IBGE code in pages of 1,000 sorted by `cod_imovel`. Themes come from the public consultation WFS, six layers per request, each feature with its SICAR theme name and declared area. Reads are cached with the regular lifetime (`GEOSUITE_CACHE_TTL_DAYS`), because the registry changes every day; `--refresh` reads them again.
- **Areas in UTM, as the SICAR declares them.** Every area of a property is planar in the SIRGAS 2000 / UTM zone of the property: MG-3121605-0C5F...38E2 measures 35,535.1827 ha, exactly its declared area (Brazil Albers gives 35,550.7 ha and the ellipsoid 35,550.1 ha). Themes are cut to the perimeter and the polygons of a group are dissolved, so overlaps count once; when a declared polygon goes past the boundary, the table shows both areas.
- **Legal Reserve weighted by area.** The requirement of Lei 12.651/2012, art. 12, is summed over the parts of the property under each IBGE biome, inside or outside the Legal Amazon (LC 124/2007; Maranhão split at 44°W), each with its share (80% forest, 35% cerrado, 20% general fields inside; 20% outside). Inside the Legal Amazon the formation is approximated by the biome. The reductions of art. 12, §§ 4 and 5, counting APP in the RL (art. 15), the transitional rules (arts. 67 and 68) and easement discounts stay out of the balance and are named in the notes.
- **The portal zip.** `--zip` reads the perimeter and the themes of one property from the zip a person downloaded from the public consultation (its nested zips of UTF-8 shapefiles, or the folder they were unzipped into). The download is behind a captcha that this code never touches.
- **The GeoParquet copy.** `--source parquet` reads perimeters from the copy WRI publishes on Source Cooperative, with DuckDB and HTTP range requests (the file is sorted in space: Buritizeiro reads 3 of 212 row groups). It is a third-party snapshot, licensed "other", that can lag behind the SICAR and has no IBGE code, so the stamp and the notes say so and a municipality is selected by the prefix of the CAR code.
- **Files.** PDF (map and summary), one PNG per page, the result as JSON, a CSV (the general table of a property, or one row per property of a dossier) and a GeoPackage (`perimeter` and `themes`, or `properties`).
- Portuguese aliases: `imovel` and `municipio`.

**Differences from v1.**

| Item | v1 | v2 |
| --- | --- | --- |
| Inputs | a state CSV and a GeoPackage exported by hand; the folder of shapefiles of one property | the SICAR web services, by CAR code or by municipality; the portal zip read as it is |
| Legal Reserve | one share for the whole property: the first biome found (`.iloc[0]`) and the Legal Amazon tested with `intersects` | a share for each part of the property, by biome and Legal Amazon, summed |
| Areas | the `area` column of the files | measured in the UTM zone of the property, matching the declared areas |
| Municipal tables | 25 properties per page (107 pages for Buritizeiro/MG) | one summary page, every property in the CSV and the GeoPackage |
| Counts | the snapshot of the exported CSV | the registry on the day of the report |

`tests/integration/test_car_sources_live.py` reads MG-3121605-0C5F...38E2 from the SICAR GeoServer and the public consultation, characterizes it, lists every registration of Buritizeiro/MG and, with DuckDB installed, reads the GeoParquet copy (`pytest tests/integration/test_car_sources_live.py --run-integration -v`). Offline, the analyses run on the demo world of `geosuite.testing.car_demo`:

```python
from shapely.geometry import box

from geosuite.analyses.car_property import PropertyCharacterization
from geosuite.core.forest_code import ReserveStatus
from geosuite.domain.car_property import AreaKey
from geosuite.domain.features import Feature
from geosuite.domain.vector_themes.vegetation import BIOME_LIMITS
from geosuite.testing import FakeFeatureService
from geosuite.testing.car_demo import DEMO_CODE, FakeCarRepository, FakeCarThemes, demo_property

record, themes = demo_property(DEMO_CODE, (-43.95, -18.20, -43.85, -18.10))
# On the real services: FeatureClient (IBGE WFS), SicarGeoServer and ConsultaThemes (SICAR)
biomes = FakeFeatureService(
    {BIOME_LIMITS.name: [Feature(box(-50, -25, -40, -10), {"bioma": "Cerrado"})]}
)
perimeter = FakeCarRepository([record]).property(DEMO_CODE)
declared = FakeCarThemes({DEMO_CODE: themes}).themes(DEMO_CODE)
result = PropertyCharacterization(biomes).run(perimeter, declared).result
assert result.crs == "EPSG:31983"  # SIRGAS 2000 / UTM zone 23S, where the SICAR measures
assert round(result.area(AreaKey.LEGAL_RESERVE).share, 2) == 0.25
# Cerrado, outside the Legal Amazon: 20% of the property
assert round(result.legal_reserve.effective_fraction, 4) == 0.2
assert result.legal_reserve.status is ReserveStatus.SURPLUS
```

## Integrated dossier from a TOML job

`geosuite dossier` reads a job file and writes one PDF per territorial unit with every theme asked for: a contents page, then the pages of each theme, with PDF bookmarks for the themes and their pages.

```bash
geosuite dossier examples/jobs/municipio_juiz_de_fora.toml --check    # the plan only: units, themes, folder
geosuite dossier examples/jobs/municipio_juiz_de_fora.toml            # every theme of geosuite in one PDF
geosuite dossier examples/jobs/imovel_car.toml                        # a CAR property from its code
geosuite dossier examples/jobs/lote_zona_da_mata.toml --workers 6     # three municipalities, one PDF each
```

A job is a small TOML file ([`examples/jobs/`](examples/jobs/)):

```toml
title = "Dossiê territorial de Juiz de Fora"

[output]
folder = "outputs"    # relative to the folder geosuite runs in
paper = "a3"          # a4, a3, a2, a1 or ief-tr
basemap = "esri"      # esri, osm or none
lang = "pt"           # pt or en
data = true           # JSON, CSV and GeoPackage of each theme beside the PDF

[run]
workers = 4           # themes measured at the same time (1 to 16)
strict = false        # true: stop at the first theme that fails

[[units]]             # one table per unit: municipality (+ uf), state, region, legal-amazon or car
municipality = "Juiz de Fora"
uf = "MG"

[themes]              # true for the defaults, or a table of options
location = true
land-cover = { years = "default", transitions = true }
slope = true
precipitation = { period = "1991-2020" }
hydrography = true
car = { source = "wfs" }
```

| Section | Keys |
| --- | --- |
| `[output]` | `folder`, `paper`, `basemap`, `lang`, `data`, `png`, `author`, `organization` (the last two override `GEOSUITE_AUTHOR` and `GEOSUITE_ORGANIZATION`) |
| `[run]` | `workers`, `strict`, `quality` (detail of the IBGE boundary: `minima`, `intermediaria` or `maxima`), `date` (the day that resolves periods such as `last-12-months`) |
| `[[units]]` | `municipality` with optional `uf`, `state`, `region`, `legal-amazon = true`, or `car` with optional `archive` (the portal zip) |
| `[themes]` | `location` (`kmz`), `land-cover` (`years`, `transitions`, `maps`), the nine raster themes (`period`), the five vector themes (`hydrography` takes `network`: `5k` or `50k`), `car` (`source`: `wfs` or `parquet`) |

Job keys and theme names are in English (`soil-carbon`, not the Portuguese alias `carbono-solo`); an unknown name stops the job with the list of available themes.

- **Checked before any download.** The job is validated as a whole: unknown keys, a `uf` without a municipality, two units in one table, a malformed CAR code, a period on a theme that has none and years outside the MapBiomas collection stop with the file name, the key and the reason (exit code 78). `--check` prints the plan and downloads nothing. Themes that do not suit a unit are left out of its plan and listed: vector themes are read for municipalities, states and CAR properties, and the CAR theme for municipalities and properties (a municipal dossier of registrations, or the characterization of the property).
- **Measured at the same time, drawn one by one.** Each theme is measured in a pool of `workers` threads: the boundary is fetched once and shared, Earth Engine statistics and the map pixels on the exact grid of the printed frame are computed there, and the HTTP adapters, the disk cache (one download per entry, whatever the number of threads) and the Earth Engine session are safe to share. Pages are then drawn on the main thread, in the order of the contents, because Matplotlib is not thread-safe, and written to the PDF as they are drawn, so a 40-page dossier never holds 40 figures in memory. The contents page is drawn last, with the real page numbers, and merged in front with pikepdf; the text is embedded as TrueType, so the PDF is searchable.
- **A theme that fails does not stop the dossier.** It stays in the contents as "não gerado" with its reason, the run ends with exit code 1, and the other themes and units are written. `--strict` (or `strict = true`) stops at the first failure instead.
- **Files.** `<unit>_dossie.pdf` (`_dossier.pdf` in English), the manifest `<unit>_dossie.json` (each theme with its status, pages, source, one-line result, files and seconds measuring and drawing) and, with `data = true`, the JSON, CSV and GeoPackage of every theme in the folder `<unit>_dossie/`. `--output-dir`, `--workers`, `--strict`, `--refresh` and `--offline` override the job. Portuguese alias: `dossie`.

The plan of a job comes from the same functions in Python:

```python
import datetime

from geosuite.workflows.jobs import parse_job, plan_job

job = parse_job(
    """
    [[units]]
    municipality = "Viçosa"
    uf = "MG"

    [[units]]
    region = "SE"

    [themes]
    land-cover = { years = "last", transitions = false }
    slope = true
    soils = true
    """,
    name="lote.toml",
)
vicosa, southeast = plan_job(job, datetime.date(2026, 12, 30))
assert [theme.key for theme in vicosa.themes] == ["land-cover", "slope", "soils"]
assert vicosa.themes[0].years == (2025,)
# The soil map is a vector theme: read for municipalities, states and CAR properties
assert [theme.key for theme in southeast.themes] == ["land-cover", "slope"]
assert [key for key, _reason in southeast.skipped] == ["soils"]
```

## Environment check and cache

`geosuite doctor` checks what a report depends on and says how to fix what is missing, one line per check with `[OK]`, `[AVISO]` or `[ERRO]` (exit code 1 when any check fails):

```bash
geosuite doctor              # Python, PROJ, GDAL, cache, fonts, extras, Earth Engine credentials and the web services
geosuite doctor --offline    # everything but the web services
geosuite doctor --ee         # also starts an Earth Engine session and runs one request
```

- **PROJ and GDAL.** A transform to SIRGAS 2000 / Brazil Albers (EPSG:10857) needs an EPSG database of version 12 or newer; an older `proj.db` on the path, often left by a PostGIS or QGIS install through `PROJ_DATA`, `PROJ_LIB` or `GDAL_DATA`, is named with the variable that points to it. GDAL must write GeoPackage, GeoJSON, FlatGeobuf and shapefiles.
- **Earth Engine.** The project (`GEOSUITE_EE_PROJECT`), the service-account key or the user credentials of `earthengine authenticate`, and, with `--ee`, a real request.
- **Web services.** One small request to each source: IBGE Localidades and Malhas, the IBGE geoserver, the ANA ArcGIS server, the SICAR GeoServer (with the TLS settings of [ADR 0001](docs/adr/0001-sicar-access.md)), the public consultation WFS and the World Imagery basemap.

`geosuite cache` shows and cleans the local cache:

```bash
geosuite cache info                                 # entries, size and download dates of each source, and the basemap tiles
geosuite cache clear --namespace sicar              # only the SICAR answers
geosuite cache clear --older-than 90                # entries downloaded more than 90 days ago
geosuite cache clear --namespace earthengine --yes  # Earth Engine results, without asking
geosuite cache clear --tiles                        # only the basemap tiles
geosuite cache clear --all                          # everything
```

Earth Engine results and the pages of the IBGE and ANA feature services never expire, because a published edition does not change, so `cache clear` (or `--refresh`) is how they are computed or read again; the boundaries, the SICAR answers and the other downloads are fetched again after `GEOSUITE_CACHE_TTL_DAYS`. `clear` asks before removing anything unless `--yes` is given.

## Domain model (preview)

Phase 2 adds the typed domain and the pure geometric and legal core. Areas are measured on the GRS80 ellipsoid, never in Web Mercator:

```python
from shapely.geometry import box

from geosuite.core.forest_code import ReserveZone, Typology, legal_reserve_requirement
from geosuite.domain import AOI, UF, Municipality

aoi = AOI(
    unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
    geometry=box(-43.60, -21.90, -43.20, -21.60),
)
aoi.label  # 'Juiz de Fora/MG'
aoi.metric_crs()  # <Projected CRS: EPSG:31983> SIRGAS 2000 / UTM zone 23S
aoi.area_ha()  # geodesic area in hectares

# Lei 12.651/2012, art. 12: shares are weighted by the area of each typology
zones = [
    ReserveZone(area_ha=500.0, in_legal_amazon=True, typology=Typology.FOREST),
    ReserveZone(area_ha=300.0, in_legal_amazon=True, typology=Typology.CERRADO),
]
req = legal_reserve_requirement(zones)
req.required_ha  # 505.0 (80% of 500 + 35% of 300)
req.balance(existing_ha=350.0).status  # ReserveStatus.DEFICIT
```

### Configuration

Settings are read from environment variables prefixed with `GEOSUITE_` or from a `.env` file (see [`.env.example`](.env.example)). `geosuite info` shows the values in effect.

| Variable | Purpose | Default |
| --- | --- | --- |
| `GEOSUITE_EE_PROJECT` | Google Cloud project registered for Earth Engine | not set |
| `GEOSUITE_EE_SERVICE_ACCOUNT_KEY` | Service-account JSON key for Earth Engine (servers, CI); user credentials when not set | not set |
| `GEOSUITE_CACHE_DIR` | Local data cache | OS user cache dir |
| `GEOSUITE_CACHE_TTL_DAYS` | Days before a cached download is fetched again (`0`: never) | `30` |
| `GEOSUITE_HTTP_TIMEOUT` | HTTP read timeout, in seconds | `30` |
| `GEOSUITE_HTTP_RETRIES` | Retries after a timeout or HTTP 429/5xx | `3` |
| `GEOSUITE_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` or `ERROR` | `INFO` |
| `GEOSUITE_AUTHOR` | Name printed in the stamp of maps | not set |
| `GEOSUITE_ORGANIZATION` | Organization printed in the stamp of maps | not set |

## Running the v1 scripts

The v1 pipelines still run as before from `legacy/`. See [legacy/README.md](legacy/README.md).

## License

MIT. See [LICENSE](LICENSE).

## Author

Pedro Luiz Rodrigues Vaz de Melo, Forest Engineer and Geospatial Data Scientist ([GitHub](https://github.com/PedroLuizskt)).
