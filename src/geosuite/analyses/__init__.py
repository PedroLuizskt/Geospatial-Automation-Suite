"""Analyses: what is measured inside an area of interest, independent of how it is drawn.

Each analysis receives its data sources as ports (:mod:`geosuite.ports`) and
returns a typed result from :mod:`geosuite.domain`; none imports an adapter,
matplotlib or the CLI. Tests run them on the fakes of :mod:`geosuite.testing`.
"""
