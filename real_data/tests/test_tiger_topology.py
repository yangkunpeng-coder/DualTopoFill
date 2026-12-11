import unittest

from real_data.adapters.tiger import grid, layer_case

try:
    import numpy as np
    from shapely.geometry import MultiPolygon, Polygon, box
except ImportError:
    Polygon = None


@unittest.skipUnless(Polygon is not None, 'TIGER optional GIS dependencies unavailable')
class TigerTopologyTests(unittest.TestCase):
    def make_case(self, geometries, level='block', resolution=64):
        features = [(dict(geoid=f'06001{i:010d}', parent_geoid='060010000000',
                          spatial_node_id=f'block:06001{i:010d}', class_id=i), geom)
                    for i, geom in enumerate(geometries, 1)]
        return layer_case('06001', level, features, grid((0, 0, 16, 16), resolution, 1), resolution, 'EPSG:4269')

    @staticmethod
    def donut(outer, *holes):
        return Polygon(outer.exterior.coords, [hole.exterior.coords for hole in holes])

    def test_full_ring_tree_multiple_matches_and_unmatched_hole(self):
        a = box(2, 2, 8, 8)
        b = box(9, 2, 13, 6)
        c = box(9, 8, 13, 12)
        nested = box(3, 3, 7, 7)
        still_hole = box(4, 4, 6, 6)
        child = MultiPolygon([self.donut(a, nested), box(0, 14, 2, 16)])
        case = self.make_case([self.donut(box(0, 0, 14, 14), a, b, c), child,
                               b, self.donut(nested, still_hole), box(4.25, 4.25, 5.75, 5.75)])
        by_id = {p['id']: p for p in case['polygons']}
        self.assertEqual({pid: p['parent_id'] for pid, p in by_id.items()},
                         {1: None, 4: 1, 5: 1, 7: None, 8: 1, 9: 5, 10: 9, 11: 10})
        self.assertEqual({(p['hole']['id'], tuple(p['paint_polygon_ids'])) for p in case['source_hole_partitions']},
                         {(2, (5,)), (3, (8,)), (6, (9,))})
        self.assertEqual((by_id[5]['class_id'], by_id[7]['class_id'], by_id[7]['source_part']), (2, 2, 1))
        self.assertEqual(by_id[10]['operation'], 'HOLE')
        self.assertEqual(case['source_feature_count'], 5)
        self.check_reference(case)

    def test_exact_tangent_partition_with_collinear_subdivision(self):
        hole = Polygon([(5, 0), (8, 4), (5, 4), (2, 4)])
        left = Polygon([(5, 0), (2, 4), (5, 4), (5, 2)])
        right = Polygon([(5, 4), (8, 4), (5, 0)])
        parent = self.donut(box(0, 0, 10, 10), hole)
        for children in ([hole], [left, right]):
            case = self.make_case([parent, *children])
            paint, *inside = case['polygons']
            partition, = case['source_hole_partitions']
            self.assertEqual(partition['paint_polygon_ids'], [p['id'] for p in inside])
            self.assertTrue(all(p['parent_id'] == paint['id'] for p in inside))
            self.check_reference(case)

    def test_tangent_with_gap_or_duplicate_is_retained(self):
        hole = Polygon([(5, 0), (8, 4), (2, 4)])
        parent = self.donut(box(0, 0, 10, 10), hole)
        left = Polygon([(5, 0), (2, 4), (5, 4)])
        for children in ([], [left], [hole, hole]):
            case = self.make_case([parent, *children])
            self.assertEqual(case['source_hole_partitions'], [])
            self.assertEqual((case['polygons'][1]['operation'], case['polygons'][1]['parent_id']), ('HOLE', 1))
            self.assertEqual(len(case['source_geoids']), 1 + len(children))

    def test_cross_layer_identities_remain_independent(self):
        county = box(1, 1, 10, 10)
        tract_case = self.make_case([county], level='tract')
        block_case = self.make_case([county], level='block')
        self.assertNotEqual(tract_case['case_id'], block_case['case_id'])
        self.assertEqual([case['polygons'][0]['source_level'] for case in (tract_case, block_case)],
                         ['tract', 'block'])
        self.assertEqual(tract_case['polygons'][0]['points'], block_case['polygons'][0]['points'])

    def test_closed_boundary_priority_change_is_detected(self):
        from tools.tiger_admission import source_raster_comparison

        def paint(pid, parent, points):
            return dict(id=pid, parent_id=parent, points=points, operation='PAINT', class_id=pid)

        left = paint(1, None, [(0, 0), (5.5, 0), (5.5, 10), (0, 10)])
        right = paint(8, None, [(5.5, 0), (10, 0), (10, 10), (5.5, 10)])
        left_child = paint(4, 1, [(5.5, 5.5), (4, 7), (4, 4)])
        right_child = paint(2, 8, [(5.5, 5.5), (7, 4), (7, 7)])
        omitted_hole = dict(left_child, id=3, operation='HOLE', class_id=None)
        case = dict(image_width=10, image_height=10, polygons=[left, right, left_child, right_child],
                    source_hole_partitions=[dict(hole=omitted_hole, paint_polygon_ids=[4])])
        comparison = source_raster_comparison(case)
        self.assertEqual(comparison['differing_pixels'], 1)
        self.assertEqual(comparison['examples'], [dict(x=5, y=5, source_class=4, normalized_class=2)])

    def test_validator_disagreement_includes_location(self):
        from tools.tiger_admission import AdmissionDisagreement, require_agreement

        spf = dict(status=2, error_code=14, polygon_id=1, related_polygon_id=2, point_index=7)
        require_agreement('test', dict(SPF=spf, DTF=dict(spf, seconds=1)))
        for field in ('status', 'error_code', 'polygon_id', 'related_polygon_id', 'point_index'):
            with self.subTest(field=field), self.assertRaises(AdmissionDisagreement):
                require_agreement('test', dict(SPF=spf, DTF=dict(spf, **{field: spf[field] + 1})))

    def check_reference(self, case):
        from compare.reference_rasterizer import little_endian_bytes, rasterize
        from real_data.adapters.tiger import source_ring_case
        from tools.tiger_reference import reference_mask

        normalized = reference_mask(case)
        source = reference_mask(source_ring_case(case))
        self.assertTrue(np.array_equal(normalized, source))
        self.assertEqual(normalized.tobytes(), little_endian_bytes(rasterize(case)))
