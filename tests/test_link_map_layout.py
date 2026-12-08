"""The link map's points stay readable when it is full and small."""
from __future__ import annotations

from itertools import combinations

import pytest

from app.analysis.service import (
    MAP_FILES,
    MAP_LINKS,
    IdentifierFilter,
    LinkMap,
    MapFile,
    MapIdentifier,
    MapLink,
)
from app.artifacts.models import EntityType
from app.ui.link_map import LinkMapWidget


def identifier(value):
    key = IdentifierFilter(EntityType.EMAIL, value, value)
    return MapIdentifier(key, 1, None, None)


@pytest.mark.parametrize("size", [(380, 300), (460, 420), (900, 600)])
def test_a_full_map_has_no_overlapping_points(qt_app, size):
    files = [MapFile(n, f"A{n}", f"file-{n}.txt", None, None, None) for n in range(MAP_FILES)]
    linked = [MapLink(identifier(f"p{n}@x.com"), "suggested", 1.0) for n in range(MAP_LINKS)]
    widget = LinkMapWidget()
    widget.resize(*size)
    widget.set_map(LinkMap(identifier("centre@x.com"), files, 3, linked, 2), "")
    boxes = [point.geometry() for point in widget.nodes()]
    assert len(boxes) == 15
    assert [pair for pair in combinations(boxes, 2) if pair[0].intersects(pair[1])] == []
    assert all(widget.rect().contains(box) for box in boxes)
    widget.deleteLater()


def test_a_files_line_number_is_in_its_tooltip_when_no_label_fits(qt_app):
    widget = LinkMapWidget()
    found = MapFile(1, "A1", "a.txt", None, 7, None)
    widget.set_map(LinkMap(identifier("c@x.com"), [found], 0, [], 0), "")
    assert widget.nodes()[1].toolTip() == "a.txt (line 7)"
    widget.deleteLater()
