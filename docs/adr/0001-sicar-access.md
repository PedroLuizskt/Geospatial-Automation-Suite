# ADR 0001: How geosuite reads the CAR (SICAR)

- Status: accepted
- Date: 2026-12-30
- Phase: 8 (CAR property and municipal dossiers)

## Context

Version 1 read the Rural Environmental Registry (CAR) from files prepared by hand:

- the property characterization read the folder of shapefiles of one property
  (`Area_do_Imovel`, `APP`, `Reserva_Legal`, `Cobertura_do_Solo`, `Servidao_Administrativa`),
  downloaded from the public consultation portal and unzipped by hand;
- the municipal dossier read a state CSV (`cod_imovel`, `municipio`, `ind_status`,
  `des_condic`, `num_area`) and a GeoPackage of perimeters, both exported by hand.

The acceptance test of Phase 8 removes those inputs: the dossier of Buritizeiro/MG must be
built without a local CSV or GeoPackage, and the property
`MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2` (Diamantina/MG) must be characterized from its
CAR code alone.

Two probes (`scripts/probe_car_sources.py`, not committed) ran on 2026-12-30 against every
candidate source. What they found:

| Source | What it serves | Result |
| --- | --- | --- |
| SICAR GeoServer, `https://geoserver.car.gov.br/geoserver/sicar/ows` | WFS 2.0 of property perimeters, one layer per state (`sicar:sicar_imoveis_<uf>`), and the history layers (`sicar:sicar_imoveis_historico_<uf>`) | Answers in 0.1 s per property, filtered by `cod_imovel` (CQL or FES) and by `cod_municipio_ibge`; paging with `count`/`startIndex` and `sortBy` has no overlap; `CountDefault` 10,000. Buritizeiro: 2,149 properties with its IBGE code. |
| The same server, TLS | | Refuses the handshake of Python's default `ssl` context (`SSLV3_ALERT_HANDSHAKE_FAILURE`). It negotiates only TLS 1.2 with static RSA key exchange (`AES256-GCM-SHA384`), a suite Python leaves out of its default list. The certificate (Sectigo) verifies. |
| Public consultation WFS, `https://consulta.car.gov.br/geoserver/ows` | 130 layers of the `consulta_publica` workspace: the 51 declared themes of a property (native vegetation, consolidated area, APP, Legal Reserve, administrative easement...), and others | Accepts Python's TLS. Every theme feature carries `cod_imovel`, the SICAR theme name (`temas_ambientais`) and its declared area (`nu_area_imovel`). It has no perimeter layer filterable by `cod_imovel`. |
| Zip of one property from the public consultation portal | Nested zips of shapefiles (`Area_do_Imovel.zip`, `Reserva_Legal.zip`...), EPSG:4674, attribute `tema` | The download is behind a captcha solved by a person. The `.dbf` files are UTF-8 without a `.cpg`, so GDAL reads them as ISO-8859-1 unless told otherwise. |
| GeoParquet on Source Cooperative, `tristangruppwri/cadastral/brazil-car-area-imovel` | A copy of every property perimeter (GeoParquet 1.1, WKB, EPSG:4326, a `bbox` covering column) | Spatially sorted: the box of Buritizeiro reads 3 of 212 row groups (43.6 MiB) in about 5 s with DuckDB. It is a third-party copy, licensed "other", older than the WFS (the probed property shows an update of 2020-01-09 there and of 2025-03-07 in the WFS) and has no IBGE municipality code. |

The probe also compared areas. The declared area of the property, 35,535.1827 ha, is exactly
its planar area in SIRGAS 2000 / UTM zone 23S (EPSG:31983); SIRGAS 2000 / Brazil Albers gives
35,550.7051 ha and the ellipsoid 35,550.1361 ha. The themes from the public consultation
measured the same way match the zip to the fourth decimal (native vegetation 35,534.5562 ha,
proposed Legal Reserve 7,364.7228 ha, APP of rivers up to 10 m 18.9711 ha).

## Decision

1. **Perimeters come from the SICAR GeoServer (WFS).** A property is read from the layer of
   its state with `CQL_FILTER=cod_imovel='<code>'`; the properties of a municipality with
   `CQL_FILTER=cod_municipio_ibge=<geocode>`, paged by 1,000 and sorted by `cod_imovel`.
   Answers are GeoJSON in SIRGAS 2000 longitude/latitude.
2. **TLS is relaxed for that host only, and only as far as the server needs.** The adapter
   mounts an httpx transport on `https://geoserver.car.gov.br` whose `ssl` context is Python's
   default list of cipher suites with `RSA+AESGCM` appended (forward-secret suites keep their
   priority). The certificate and the host name are still verified against the certifi roots;
   no other host is affected. The day the server offers ECDHE suites, the default context
   works again and the mount can go.
3. **Themes come from the public consultation WFS.** The themes of a property are read from
   the 51 theme layers with `CQL_FILTER=cod_imovel IN ('<code>')`, six layers per request, as
   the QGIS plugin "Consulta SICAR" 1.0.1 does. Each feature keeps its SICAR theme name and
   declared area.
4. **The portal zip is the offline source.** `--zip <file>` reads the perimeter and the themes
   of one property from the zip a person downloaded from the portal. The code never downloads
   it and never touches the captcha: getting past an access control is out of scope for this
   project. The `.dbf` files are read as UTF-8, then as ISO-8859-1 if that fails.
5. **The GeoParquet copy is an optional fallback, flagged in the stamp.** `--source parquet`
   reads perimeters from it with DuckDB (the optional extra `parquet`), filtered by the
   `bbox` column and by the prefix `<UF>-<geocode>-` of the CAR code, since the copy has no
   IBGE code. Its provenance names WRI on Source Cooperative and the license, so a report
   built from it never passes for the official registry.
6. **Areas of properties are planar in the SIRGAS 2000 / UTM zone of the property**, the
   convention of the SICAR, so the measured area of a property equals its declared area.
7. **Reads are cached with the regular lifetime** (`GEOSUITE_CACHE_TTL_DAYS`, 30 days by
   default), because the registry changes every day; `--refresh` reads it again.

## Consequences

- Both acceptance runs need nothing but the CAR code or the municipality name.
- A report is as current as the registry: two runs a month apart can differ, and the stamp
  dates each source.
- The TLS exception is explicit, small and tested; it can be removed without touching the
  adapters.
- When the SICAR servers are down, a property can still be characterized from its zip, and
  a dossier can still be built from the GeoParquet copy, marked as such.
- Out of scope: downloading the portal zip automatically and the history layers
  (`sicar_imoveis_historico_<uf>`).
