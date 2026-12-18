"""Vector themes: maps read from web feature services (IBGE WFS, ANA ArcGIS REST).

* :mod:`~geosuite.domain.vector_themes.base`: what a polygon theme is (its
  layer, how a feature gets its class, its colors);
* :mod:`~geosuite.domain.vector_themes.ibge`: the IBGE GeoServer that serves
  the BDiA maps at 1:250,000;
* :mod:`~geosuite.domain.vector_themes.soils`,
  :mod:`~geosuite.domain.vector_themes.geomorphology` and
  :mod:`~geosuite.domain.vector_themes.vegetation`: the BDiA themes (the last
  one also holds the biomes);
* :mod:`~geosuite.domain.vector_themes.drainage`: the ANA drainage network
  (BHO 2017), its lengths and its springs;
* :mod:`~geosuite.domain.vector_themes.results`: what was measured over a unit.
"""
