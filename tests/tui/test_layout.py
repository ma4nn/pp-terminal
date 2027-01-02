"""
    Copyright (C) 2025 Dipl.-Ing. Christoph Massmann <chris@dev-investor.de> and contributors

    This file is part of pp-terminal.

    pp-terminal is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    pp-terminal is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with pp-terminal. If not, see <http://www.gnu.org/licenses/>.
"""

from typing import Any

import pytest
from textual.geometry import Region

from pp_terminal.tui.layout import Layout, Split


def _layout() -> Layout[str]:
    panels = Layout('a')
    panels.split('a', 'b', is_vertical=False)
    panels.split('a', 'c', is_vertical=True)
    return panels


def _sizes(panels: Layout[str]) -> dict[str, Region]:
    return dict(panels.regions(Region(0, 0, 100, 40)))


def test_split_in_the_direction_of_its_split_halves_the_place_of_the_panel() -> None:
    panels = Layout('a')
    panels.split('a', 'b', is_vertical=False)
    panels.split('a', 'c', is_vertical=False)

    assert panels.leaves() == ['a', 'c', 'b']
    assert [region.width for region in _sizes(panels).values()] == [25, 25, 50]


def test_split_across_its_split_nests_the_panel() -> None:
    regions = _sizes(_layout())

    assert regions == {'a': Region(0, 0, 50, 20), 'c': Region(0, 20, 50, 20), 'b': Region(50, 0, 50, 40)}


def test_regions_fill_the_place_without_gaps() -> None:
    panels = Layout('a')
    for new in 'bcd':
        panels.split('a', new, is_vertical=False)

    regions = [region for _, region in panels.regions(Region(0, 0, 99, 10))]

    assert sum(region.width for region in regions) == 99
    assert all(region.x + region.width == following.x for region, following in zip(regions, regions[1:]))


def test_removed_panel_leaves_its_place_to_its_neighbour() -> None:
    panels = Layout('a')
    panels.split('a', 'b', is_vertical=False)
    panels.split('b', 'c', is_vertical=False)

    panels.remove('b')

    assert [(panel, region.width) for panel, region in panels.regions(Region(0, 0, 100, 40))] == [('a', 75), ('c', 25)]


def test_split_with_a_single_panel_left_is_replaced_by_it() -> None:
    panels = _layout()

    panels.remove('c')

    assert _sizes(panels) == {'a': Region(0, 0, 50, 40), 'b': Region(50, 0, 50, 40)}


def test_split_left_in_a_split_of_the_same_direction_is_merged_into_it() -> None:
    panels = Layout('a')
    panels.split('a', 'b', is_vertical=False)
    panels.split('a', 'c', is_vertical=True)
    panels.split('c', 'd', is_vertical=False)

    panels.remove('a')

    assert isinstance(panels.root, Split)
    assert panels.root.children == ['c', 'd', 'b']
    assert _sizes(panels) == {'c': Region(0, 0, 25, 40), 'd': Region(25, 0, 25, 40), 'b': Region(50, 0, 50, 40)}


def test_last_panel_is_not_removed() -> None:
    with pytest.raises(ValueError):
        Layout('a').remove('a')


def test_swapped_panels_take_the_place_of_each_other() -> None:
    panels = _layout()

    panels.swap('c', 'b')

    assert _sizes(panels) == {'a': Region(0, 0, 50, 20), 'b': Region(0, 20, 50, 20), 'c': Region(50, 0, 50, 40)}


def test_resize_moves_the_border_of_the_nearest_split_in_that_direction() -> None:
    panels = _layout()

    assert panels.resize('c', is_vertical=False, step=.2)
    assert _sizes(panels) == {'a': Region(0, 0, 70, 20), 'c': Region(0, 20, 70, 20), 'b': Region(70, 0, 30, 40)}


def test_resize_keeps_a_minimum_size_of_the_neighbour() -> None:
    panels = _layout()

    panels.resize('a', is_vertical=True, step=1)

    assert not panels.resize('a', is_vertical=True, step=.1)
    assert _sizes(panels)['c'].height == 4


def test_resize_without_a_split_in_that_direction_is_refused() -> None:
    panels = Layout('a')
    panels.split('a', 'b', is_vertical=False)

    assert not panels.resize('a', is_vertical=True, step=.1)


def test_layout_is_restored_from_its_dict() -> None:
    panels = _layout()
    panels.resize('a', is_vertical=False, step=.1)

    data = panels.to_dict(lambda panel: {'line': panel})
    restored = Layout[str].from_dict(data, lambda data: str(data['line']))

    assert data == {'columns': [{'rows': [{'line': 'a'}, {'line': 'c'}], 'sizes': [.5, .5]}, {'line': 'b'}], 'sizes': [.6, .4]}
    assert _sizes(restored) == _sizes(panels)


@pytest.mark.parametrize('data', [
    'a',
    {'columns': [{'line': 'a'}]},
    {'rows': {'line': 'a'}},
])
def test_invalid_dict_is_refused(data: Any) -> None:
    with pytest.raises(ValueError):
        Layout[str].from_dict(data, lambda data: str(data['line']))


def test_invalid_sizes_are_taken_as_equal() -> None:
    restored = Layout[str].from_dict({'columns': [{'line': 'a'}, {'line': 'b'}], 'sizes': [1, -1]}, lambda data: str(data['line']))

    assert [region.width for region in _sizes(restored).values()] == [50, 50]


def test_resize_next_to_a_panel_below_the_minimum_size_is_refused() -> None:
    panels = Layout('a')
    for previous, new in zip('abcdef', 'bcdefg'):
        panels.split(previous, new, is_vertical=False)

    assert not panels.resize('g', is_vertical=False, step=.05)
    assert all(region.width >= 0 for _, region in panels.regions(Region(0, 0, 200, 40)))


def test_neighbour_is_the_nearest_panel_in_that_direction() -> None:
    panels = _layout()
    region = Region(0, 0, 100, 40)

    assert panels.neighbour('c', region, (1, 0)) == 'b'
    assert panels.neighbour('c', region, (0, -1)) == 'a'
    assert panels.neighbour('b', region, (-1, 0)) == 'a'  # the upper one of both beside it
    assert panels.neighbour('a', region, (-1, 0)) is None
