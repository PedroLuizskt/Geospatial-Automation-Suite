"""Adapters for the IBGE data services (``servicodados.ibge.gov.br``).

* :mod:`.localidades`: official list of municipalities (API de Localidades v1).
* :mod:`.malhas`: official boundaries of regions, states and municipalities
  (API de Malhas v3, GeoJSON in SIRGAS 2000).

Both read through the shared cache, so each payload is downloaded once per
cache lifetime and the commands keep working offline.
"""
