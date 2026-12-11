"""Exact closed pixel-center reference for TIGER diagnostics, including invalid ring trees."""

from collections import defaultdict

import numpy as np

from compare.reference_rasterizer import Ring, depths


def reference_mask(case):
    """Apply exact ring coverage in ascending winner priority, without a C validator.

    A ring's closed coverage is the union of its even/odd interior and exact
    segment hits. Integer rational crossings avoid tolerance at shared edges.
    """
    width, height = case['image_width'], case['image_height']
    output = np.zeros((height, width), dtype='<u4')
    polygons = case['polygons']
    ids = depths(polygons)
    for polygon in sorted(polygons, key=lambda p: (ids[p['id']], p['operation'] == 'HOLE', -p['id'])):
        ring = Ring(polygon, ids[polygon['id']])
        scale = ring.scale
        half = scale // 2
        toggles = defaultdict(list)
        boundary = defaultdict(list)
        for ax, ay, bx, by, _, _, _, _, _, _ in ring.edges:
            if ay > by:
                ax, ay, bx, by = bx, by, ax, ay
            first = max(0, -((half - ay) // scale))
            last = min(height - 1, (by - half) // scale)
            if first > last:
                continue
            if ay == by:
                left = -((half - min(ax, bx)) // scale)
                right = (max(ax, bx) - half) // scale + 1
                boundary[first].append((left, right))
                continue
            dy = by - ay
            dx = bx - ax
            denominator = scale * dy
            for y in range(first, last + 1):
                center_y = y * scale + half
                numerator = (ax - half) * dy + (center_y - ay) * dx
                quotient, remainder = divmod(numerator, denominator)
                if remainder == 0:
                    boundary[y].append((quotient, quotient + 1))
                if center_y < by:
                    toggles[y].append(quotient + bool(remainder))
        for y, row in toggles.items():
            row.sort()
            if len(row) % 2:
                raise ValueError(f'Odd number of crossings for polygon {polygon["id"]} at row {y}')
            for left, right in zip(row[::2], row[1::2]):
                output[y, max(0, left):min(width, right)] = ring.label
        for y, spans in boundary.items():
            for left, right in spans:
                output[y, max(0, left):min(width, right)] = ring.label
    return output
