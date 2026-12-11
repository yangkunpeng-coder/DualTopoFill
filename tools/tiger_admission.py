"""TIGER rejection provenance and source-ring raster equivalence checks."""

import hashlib

from real_data.adapters.tiger import source_ring_case


class AdmissionDisagreement(RuntimeError):
    def __init__(self, case_id, result):
        super().__init__(f'TIGER validator mismatch: {case_id}: {result}')
        self.result = result


def require_agreement(case_id, result):
    fields = ('status', 'error_code', 'polygon_id', 'related_polygon_id', 'point_index')
    decisions = {tuple(row[field] for field in fields) for row in result.values()}
    if len(decisions) != 1:
        raise AdmissionDisagreement(case_id, result)


def reject_rings(case, result):
    by_id = {p['id']: p for p in case['polygons']}
    fields = ('id', 'parent_id', 'operation', 'class_id', 'source_geoid', 'source_parent_geoid',
              'source_spatial_node_id', 'source_part', 'source_ring')
    return {label: {field: {key: by_id[decision[field]][key] for key in fields}
                    for field in ('polygon_id', 'related_polygon_id') if decision.get(field) in by_id}
            for label, decision in result.items()}


def source_raster_comparison(case, normalized=None):
    from tools.tiger_reference import reference_mask

    source = reference_mask(source_ring_case(case))
    if normalized is None:
        normalized = reference_mask(case)
    difference = source != normalized
    count = int(difference.sum())
    examples = []
    if count:
        import numpy as np
        for y, x in zip(*np.nonzero(difference)):
            examples.append(dict(x=int(x), y=int(y), source_class=int(source[y, x]),
                                 normalized_class=int(normalized[y, x])))
            if len(examples) == 16:
                break
    return dict(source_sha256=hashlib.sha256(memoryview(source)).hexdigest(),
                normalized_sha256=hashlib.sha256(memoryview(normalized)).hexdigest(),
                pixels=int(source.size), differing_pixels=count, examples=examples)
