"""Analytic nested rectangle families for the central diagnostic mode."""

import hashlib
from array import array

from compare.reference_rasterizer import little_endian_bytes


def diagnostic_cases(sizes):
    for contact in (False, True):
        for size in sizes:
            width, top = 4 * size, 0.5 if contact else 0.0
            task = 'boundary_contact' if contact else 'interior'
            identifier = f'{task}-{size}'
            polygons = [
                dict(id=i + 1, parent_id=i or None, operation='PAINT', class_id=i + 1,
                     points=[[i, top], [width - i, top], [width - i, 1.0], [i, 1.0]])
                for i in range(size)
            ]
            # At the pixel center, the deepest covering ring has this analytic rank.
            labels = array('I', (min(x, width - 1 - x, size - 1) + 1 for x in range(width)))
            yield (
                dict(case_id=identifier, source_task=f'{task}/{size}', image_width=width,
                     image_height=1, polygons=polygons),
                dict(expected_status='accept', mask_sha256=hashlib.sha256(little_endian_bytes(labels)).hexdigest(),
                     N=width, H=1, dtf_pixel_writes=width,
                     spf_pixel_writes=width + sum(width - 2 * i for i in range(size))),
            )
