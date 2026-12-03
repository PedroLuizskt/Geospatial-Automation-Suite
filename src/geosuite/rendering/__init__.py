"""Rendering: map sheets in the IEF-TR layout, drawn with matplotlib.

The layout comes from the v1 maps (main map on the left, a column of framed
panels on the right) and is rebuilt here with measured cartography:

* :mod:`.layout`: :class:`~.layout.MapSheet`, the page, laid out in inches so
  the printed scale is known exactly;
* :mod:`.cartography`: graticule, scale bar and true-north arrow;
* :mod:`.panels`: title, location insets, key-value tables, legend and stamp,
  laid out in points so they fit any paper size;
* :mod:`.basemaps`: satellite or street tiles, optional and never fatal;
* :mod:`.labels` and :mod:`.styles`: words (pt-BR or English) and looks.

Figures are built with :class:`matplotlib.figure.Figure`, never with pyplot, so
rendering keeps no global state and needs no GUI backend.
"""
