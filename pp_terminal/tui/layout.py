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

from dataclasses import dataclass
from typing import Any, Callable, cast

from textual.geometry import Region

MAX_PANELS = 8
MIN_SIZE = 0.1  # of its split


@dataclass
class Split[T]:
    children: list['Split[T] | T']
    sizes: list[float]  # adding up to 1
    is_vertical: bool  # the children below each other instead of beside


class Layout[T]:
    """Panels as a tree of splits beside or below each other, like in tmux or vim"""

    def __init__(self, root: Split[T] | T) -> None:
        self.root = root

    def leaves(self) -> list[T]:
        def walk(node: Split[T] | T) -> list[T]:
            return [leaf for child in node.children for leaf in walk(child)] if isinstance(node, Split) else [node]

        return walk(self.root)

    def _parent(self, node: Split[T] | T) -> tuple[Split[T] | None, int]:
        def find(split: Split[T] | T) -> tuple[Split[T] | None, int]:
            if not isinstance(split, Split):
                return None, -1
            for index, child in enumerate(split.children):
                if child is node:
                    return split, index
                if (found := find(child))[0] is not None:
                    return found
            return None, -1

        return find(self.root)

    def _replace(self, node: Split[T] | T, by: Split[T] | T) -> None:
        parent, index = self._parent(node)
        if parent is None:
            self.root = by
        else:
            parent.children[index] = by

    def split(self, leaf: T, new: T, is_vertical: bool) -> None:
        parent, index = self._parent(leaf)
        if parent is not None and parent.is_vertical == is_vertical:
            parent.sizes[index] /= 2
            parent.children.insert(index + 1, new)
            parent.sizes.insert(index + 1, parent.sizes[index])
        else:
            self._replace(leaf, Split([leaf, new], [.5, .5], is_vertical))

    def remove(self, leaf: T) -> None:
        parent, index = self._parent(leaf)
        if parent is None:
            raise ValueError('the last panel cannot be removed')

        size = parent.sizes.pop(index)
        parent.children.pop(index)
        parent.sizes[max(index - 1, 0)] += size  # its neighbour takes its place
        if len(parent.children) > 1:
            return

        remaining = parent.children[0]
        grandparent, position = self._parent(parent)
        if isinstance(remaining, Split) and grandparent is not None and remaining.is_vertical == grandparent.is_vertical:
            grandparent.children[position:position + 1] = remaining.children
            grandparent.sizes[position:position + 1] = [share * grandparent.sizes[position] for share in remaining.sizes]
        else:
            self._replace(parent, remaining)

    def swap(self, leaf: T, other: T) -> None:
        (parent, index), (other_parent, other_index) = self._parent(leaf), self._parent(other)
        if parent is None or other_parent is None:
            raise ValueError('a single panel cannot be swapped')

        parent.children[index], other_parent.children[other_index] = other, leaf

    def resize(self, leaf: T, is_vertical: bool, step: float) -> bool:
        """Moves the border after the branch of the leaf, or before it for the last one, in the nearest split of that direction"""
        node: Split[T] | T = leaf
        while (found := self._parent(node))[0] is not None:
            parent, index = cast(tuple[Split[T], int], found)
            if parent.is_vertical == is_vertical:
                neighbour = index + 1 if index + 1 < len(parent.children) else index - 1
                # neither falls below the minimum, without the residue of floats
                step = round(min(step, max(parent.sizes[neighbour] - MIN_SIZE, 0)) if step > 0 else max(step, min(MIN_SIZE - parent.sizes[index], 0)), 6)
                parent.sizes[index] += step
                parent.sizes[neighbour] -= step
                return step != 0
            node = parent

        return False

    def neighbour(self, leaf: T, region: Region, direction: tuple[int, int]) -> T | None:
        """The nearest panel in that direction that overlaps it on the other axis"""
        regions = dict(self.regions(region))
        own, (x, y) = regions[leaf], direction

        def distance(other: Region) -> int | None:
            if x:
                gap = other.x - own.right if x > 0 else own.x - other.right
                overlap = min(own.bottom, other.bottom) - max(own.y, other.y)
            else:
                gap = other.y - own.bottom if y > 0 else own.y - other.bottom
                overlap = min(own.right, other.right) - max(own.x, other.x)
            return gap if gap >= 0 and overlap > 0 else None

        candidates = [(gap, abs(other.y - own.y) + abs(other.x - own.x), index, panel)
                      for index, (panel, other) in enumerate(regions.items()) if panel is not leaf and (gap := distance(other)) is not None]
        return min(candidates, key=lambda candidate: candidate[:3])[3] if candidates else None

    def regions(self, region: Region) -> list[tuple[T, Region]]:
        def place(node: Split[T] | T, region: Region) -> list[tuple[T, Region]]:
            if not isinstance(node, Split):
                return [(node, region)]

            length, total, edges = region.height if node.is_vertical else region.width, 0.0, [0]
            for size in node.sizes:
                total += size
                edges.append(round(total / sum(node.sizes) * length))  # they fill it without gaps
            return [placed for child, start, end in zip(node.children, edges, edges[1:])
                    for placed in place(child, Region(region.x, region.y + start, region.width, end - start) if node.is_vertical
                                        else Region(region.x + start, region.y, end - start, region.height))]

        return place(self.root, region)

    def to_dict(self, leaf_to_dict: Callable[[T], dict[str, Any]]) -> dict[str, Any]:
        def convert(node: Split[T] | T) -> dict[str, Any]:
            if not isinstance(node, Split):
                return leaf_to_dict(node)
            return {'rows' if node.is_vertical else 'columns': [convert(child) for child in node.children], 'sizes': [round(size, 4) for size in node.sizes]}

        return convert(self.root)

    @classmethod
    def from_dict(cls, data: Any, leaf_from_dict: Callable[[dict[str, Any]], T]) -> 'Layout[T]':
        def convert(node: Any) -> Split[T] | T:
            if not isinstance(node, dict):
                raise ValueError(f'not a panel or split: {node}')
            children = node.get('rows', node.get('columns'))
            if children is None:
                return leaf_from_dict(node)
            if not isinstance(children, list) or len(children) < 2:
                raise ValueError(f'a split needs at least two panels: {node}')

            sizes = node.get('sizes')
            if not isinstance(sizes, list) or len(sizes) != len(children) or not all(isinstance(size, (int, float)) and size > 0 for size in sizes):
                sizes = [1] * len(children)
            return Split([convert(child) for child in children], [size / sum(sizes) for size in sizes], 'rows' in node)

        return cls(convert(data))
