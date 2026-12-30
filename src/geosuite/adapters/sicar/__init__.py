"""Adapters for the CAR (Cadastro Ambiental Rural): SICAR services, GeoParquet copy, portal zip.

* :mod:`.geoserver`: property perimeters from the SICAR GeoServer (WFS), with
  the TLS settings that server needs (ADR 0001);
* :mod:`.consulta`: the themes declared in a property, from the WFS of the
  public consultation (``consulta.car.gov.br``);
* :mod:`.parquet`: property perimeters from the GeoParquet copy on Source
  Cooperative, read with DuckDB (optional extra ``parquet``);
* :mod:`.archive`: the perimeter and the themes of one property from the zip a
  person downloaded from the public consultation portal.

Every answer is a :class:`~geosuite.domain.car.CarRead` or
:class:`~geosuite.domain.car.CarThemes`, geometries in SIRGAS 2000
longitude/latitude, with the provenance cited in the stamp of the reports.
"""
