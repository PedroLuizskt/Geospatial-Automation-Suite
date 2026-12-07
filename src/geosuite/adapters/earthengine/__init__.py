"""Google Earth Engine adapters: the session, and the client behind the gateway port.

Only this package imports ``ee`` (the optional ``earthengine-api`` dependency,
installed with ``pip install "geosuite[ee]"``). Analyses talk to
:class:`geosuite.ports.EarthEngineGateway`; tests replace it with
:class:`geosuite.testing.FakeEarthEngineGateway`.
"""
