"""Adapters: the edges of the hexagon, where ``geosuite`` talks to the outside world.

Each adapter implements a port from :mod:`geosuite.ports` (or supports one, like
the HTTP client and the disk cache) and is the only place that knows URLs,
payload formats and retry rules. The domain, the core and the analyses never
import this package.
"""
