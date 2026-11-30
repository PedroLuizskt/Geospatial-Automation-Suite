# Legacy pipelines (v1)

This folder freezes the original v1 scripts, written during an internship, exactly as they were at the [v1.0.0 tag](https://github.com/PedroLuizskt/Geospatial-Automation-Suite/releases/tag/v1.0.0). They stay here as a reference, and as the baseline for parity tests, while v2 is built. The folder will be removed in the v2.0.0 release. Linters, type-checking and pre-commit hooks skip it on purpose.

## Layout

| Path | Content |
| --- | --- |
| `pipelines/` | Thematic pipelines: municipal and property CAR dossiers, soils, geomorphology, hydrography, vegetation and biomes, precipitation, land surface temperature, multitemporal land cover |
| `gee_snippets/` | Earth Engine analyses: slope, soil carbon, forest classification, tree-proximate people, NDVI |
| `requirements.txt` | v1 dependencies (unpinned) |

## Running a v1 script

1. Create a separate virtual environment and install `legacy/requirements.txt`.
2. Download the input data from the [Google Drive folder](https://drive.google.com/drive/folders/1X7DmXw88nwcVNRUOHANM8g19bBM2alZI?usp=drive_link).
3. Edit the paths in the `Config` dataclass at the top of the script.
4. Run it, for example `python legacy/pipelines/soil_.py`.

## Known issues

These were found in the Phase 0 audit. v2 removes them by design, and each one becomes a regression test in the phase that rewrites the module.

| Issue | Where | Effect |
| --- | --- | --- |
| `os` is used without being imported | `gee_snippets/terrain_analysis.py` | `NameError` on every run |
| Two complete scripts in one file, with two `__main__` blocks | `pipelines/soil_.py` | Running it executes both versions in sequence |
| Municipalities are selected by name only, without the state | 8 scripts | Homonyms such as "Bom Jesus" are merged across states |
| Fixed 0.09 ha pixel area applied to pixel counts | `pipelines/multitemporal_.py` | Areas are overestimated when the raster is in geographic coordinates |
| First intersecting biome picked for the Legal Reserve rule | `pipelines/rural_property_caracterization.py` | Properties that cross two biomes may get the wrong percentage |
