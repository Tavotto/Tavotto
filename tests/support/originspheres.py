"""Open the Origin 3D line-and-symbol sample although its spheres are not drawn.

Origin draws the symbols of this reader as lit spheres, so projects that use it
are refused. The perspective, style and write-back cases built on the sample stay
in force for the day spheres are drawn.
"""

from tavotto.engine import originspatial


def allow_spheres(monkeypatch):
    monkeypatch.setattr(originspatial, "require_flat_symbols", lambda: None)
