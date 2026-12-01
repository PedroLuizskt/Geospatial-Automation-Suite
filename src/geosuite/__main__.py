"""Allow ``python -m geosuite`` as an alias for the ``geosuite`` command."""

from geosuite.cli import run

if __name__ == "__main__":  # pragma: no branch - module is only ever run as __main__
    run()
