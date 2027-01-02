# Contributing

This project is developed in phases (see the roadmap in the [README](README.md)). Each phase lands as one pull request that passes the same gates locally and in CI.

## Development setup

Python 3.12 or newer.

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
pre-commit install
```

Linux and macOS:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
pre-commit install
```

Optional extras: `.[ee]` installs the Google Earth Engine client (`python -m pip install -e ".[dev,ee]"`); `.[parquet]` installs DuckDB, which reads the GeoParquet copy of the CAR (`--source parquet`) and is part of `dev`, so its adapter is tested everywhere.

The mypy hook of pre-commit checks a snapshot of the staged files (`scripts/precommit_mypy.py` copies the git index to `.mypy_cache/precommit/`), so a commit is type-checked exactly as it will be stored, whatever else is changed or untracked in the working tree.

## Quality gates

| Gate | Command | Rule |
| --- | --- | --- |
| Lint and format | `ruff check .` and `ruff format --check .` | No findings |
| Types | `mypy` | Strict mode over `src`, `tests`, `scripts` and `noxfile.py` |
| Tests | `pytest --cov` | All green, branch coverage of at least 95%; every docstring example runs |
| Everything, as CI runs it | `nox` | Sessions `lint`, `typecheck` and `tests` |

The default test suite never touches the network. Tests marked `integration` (external HTTP services) or `ee` (Google Earth Engine) run only with `pytest --run-integration` or `pytest --run-ee`; `pytest tests/earthengine --run-ee -v` measures every raster theme over a small sample on the real Earth Engine and is the first check after changing a dataset or recipe. Likewise, `pytest tests/integration/test_vector_sources_live.py --run-integration -v` reads every layer of the vector themes (IBGE WFS and ANA ArcGIS) over a small box of Juiz de Fora; run it before changing a layer or its attributes. `pytest tests/integration/test_car_sources_live.py --run-integration -v` does the same for the CAR: the SICAR GeoServer (with the TLS settings of [ADR 0001](docs/adr/0001-sicar-access.md)), the public consultation WFS and the GeoParquet copy. CAR sources are replaced in tests by `geosuite.testing.car_demo` (`FakeCarRepository`, `FakeCarThemes`, a demo property and a grid of registrations for a municipality). Feature services are replaced in tests by `geosuite.testing.FakeFeatureService`, and `geosuite.testing.vector_demo` holds a ready world for every vector theme. Earth Engine is replaced in tests by `geosuite.testing.FakeEarthEngineGateway`, which answers from tables (land cover) or from surfaces of `(value, area)` patches (recipes) given in advance and draws plausible map pixels; `geosuite.testing.demo` holds a ready world for every theme of the catalog.

`python scripts/check_endpoints.py` (or `nox -s endpoints`) smoke-checks the external services used by the data adapters. Add `--ee --ee-project <project>` to include the Earth Engine assets.

`geosuite doctor` is the user-facing version of that check: PROJ, GDAL, the cache, the fonts, the extras, the Earth Engine credentials and one request to each web service, with the fix for what is missing. The dossier (`geosuite.workflows.dossier`) measures its themes in threads and draws them on the main thread: anything a theme measures must be safe to share between threads (the HTTP client, `DiskCache`, `EarthEngineSession`, `SharedBoundaries`), and anything that touches Matplotlib belongs in the draw step. The boundary of the unit is one object shared by every theme, so it is never changed in place: `shapely.prepare` on a shared geometry crashes the process when two threads use it (the GEOS indexes of a prepared geometry are built lazily, without a lock), which is why `clip_to` prepares a private copy. A native crash prints the stack of every thread, because `geosuite` turns on `faulthandler`. `tests/smoke/test_cli_dossier.py` runs a job end to end on the demo worlds.

HTTP adapters are tested with [respx](https://lundberg.github.io/respx/) against responses recorded from the real services in `tests/fixtures/<service>/`. Refresh them with the recorder scripts instead of editing them; each writes a `manifest.json` with the sources and their SHA-256:

- `python scripts/record_ibge_fixtures.py`: IBGE responses (a test fails when a fixture no longer matches its manifest);
- `python scripts/record_mapbiomas_fixtures.py --municipal-xlsx <file> [--ee]`: the MapBiomas legend and the official areas of the parity units (`tests/parity`), plus, with `--ee`, the same areas measured by `geosuite`. The municipal workbook is downloaded by hand from the link the script prints.

`tests/fixtures/features/` is the exception: pages of the IBGE WFS and of the ANA ArcGIS servers in the exact shape they answered a probe in December 2026 (envelopes, identifiers and attributes kept, geometries simplified to stay small). The live test of the vector themes is what checks them against the servers.

`tests/fixtures/sicar/` is another: the answers of the SICAR GeoServer and of the public consultation for MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2 as they came on 2026-12-30 (theme polygons simplified to about 30 m), and the zip of that property downloaded from the portal (39 KB), which the archive adapter reads as it is. The live test of the CAR sources is what checks them against the servers.

Decisions that shape the adapters are recorded in `docs/adr/` (one Markdown file per decision, numbered).

## Branches and commits

- One branch per roadmap phase, named `phase-N/<slug>`, merged into `main` through a pull request.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org/). The type and scope stay in English, because the release tooling reads them, and the description is written in Brazilian Portuguese:
  - `feat(ibge): adiciona cliente de Malhas para regiões, estados e municípios`
  - `fix(core): corrige área calculada em projeção não equivalente`
  - `test(ee): adiciona FakeEarthEngineGateway`

## Conventions

- Code, identifiers and docstrings are in English. Docstrings follow the Google style.
- Log lines use the markers `[INFO]`, `[OK]`, `[AVISO]` and `[ERRO]`.
- The repository versions code, never data. Rasters, shapefiles, GeoPackages, Parquet and PDFs stay out of git; small fixtures (under 50 KB, recorded or hand-made) go in `tests/fixtures/`.
- No emojis in code, comments, logs or documentation.
- Analyses that can run at the same time go through `geosuite.workflows.concurrency.run_all`, which keeps the order of the tasks and turns an expected failure (`GeoSuiteError` or `ValueError`) into an outcome instead of an exception, unless `strict`; any other exception is a bug and propagates. Tasks measure; they never draw.
- Maps use Matplotlib's object-oriented API (`matplotlib.figure.Figure`), never `pyplot`, and are saved at their exact paper size, never with `bbox_inches="tight"`, which would change the printed scale. Tests render on the Agg backend and never download basemap tiles.
- `legacy/` is frozen reference code. Do not edit it.
