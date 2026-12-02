"""Workflows: use cases that combine ports into the steps a user asks for.

A workflow depends on the ports, never on a concrete adapter; the ``open_*``
factories are the only place where adapters are built from the settings
(the composition root), so the CLI, notebooks and tests share one wiring.
"""
