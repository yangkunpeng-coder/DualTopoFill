import json
import tempfile
import unittest
from pathlib import Path

from real_data.adapters.tiger import grid, layer_case, verify_prepared, exact_coordinate
from real_data.adapters.registry import create_adapter

try:
    from shapely.geometry import box, Polygon, MultiPolygon
    GIS = True
except ImportError:
    GIS = False


@unittest.skipUnless(GIS,'TIGER optional GIS dependencies unavailable')
class TigerTests(unittest.TestCase):
    def row(self,geoid,label):
        return dict(geoid=geoid,parent_geoid=geoid[:11],spatial_node_id='bg:'+geoid,class_id=label)

    def test_aspect_and_shared_grid(self):
        g=grid((0,0,10,5),102,1)
        self.assertEqual((g['width'],g['height']),(102,52))
        c=layer_case('06001','bg',[(self.row('060010000011',1),box(0,0,10,5))],g,102,'EPSG:4269')
        self.assertEqual((c['image_width'],c['image_height']),(102,52))
        self.assertEqual(set(tuple(x) for x in c['polygons'][0]['points']),{(1.,1.),(81.,1.),(81.,41.),(1.,41.)})

    def test_exact_affine_and_dyadic_scale(self):
        from fractions import Fraction
        import math
        bounds=(-122.441123,34.212343,-120.234222,35.875123)
        for res in (512,1024,2048,4096):
            g=grid(bounds,res,1)
            for x in (bounds[0],-122.4,-121.8,bounds[2]):
                mapped=exact_coordinate(x,bounds[0],g['scale_exponent'],1)
                self.assertEqual(Fraction(mapped),1+(Fraction(x)-Fraction(bounds[0]))*Fraction(g['scale']))
            self.assertEqual(math.frexp(g['scale'])[0],0.5)
            self.assertLessEqual(g['mapped_extent'][0],res-2)

    def test_inexact_affine_aborts(self):
        # Adding a padding pixel loses a sub-ULP coordinate; no silent repair.
        with self.assertRaises(ValueError):exact_coordinate(2.**-60,0.,0,1)

    def test_true_hole_and_island(self):
        parent=Polygon(box(0,0,10,10).exterior.coords,[box(2,2,8,8).exterior.coords])
        c=layer_case('06001','bg',[(self.row('060010000011',1),parent),(self.row('060010000012',2),box(3,3,7,7))],grid((0,0,10,10),32,1),32,'EPSG:4269')
        p,h,i=c['polygons'];self.assertEqual((p['operation'],h['operation'],i['operation']),('PAINT','HOLE','PAINT'))
        self.assertEqual(h['parent_id'],p['id']);self.assertEqual(i['parent_id'],h['id']);self.assertEqual(i['class_id'],2)

    def test_multipart_preserves_identity(self):
        row=self.row('060010000011',42)
        c=layer_case('06001','bg',[(row,MultiPolygon([box(0,0,1,1),box(3,3,4,4)]))],grid((0,0,5,5),32,1),32,'EPSG:4269')
        self.assertEqual(len(c['polygons']),2)
        self.assertEqual({p['class_id'] for p in c['polygons']},{42})
        self.assertEqual(c['source_feature_count'],1)

    def test_exact_child_keeps_source_hole_provenance(self):
        ring=box(2,2,8,8);parent=Polygon(box(0,0,10,10).exterior.coords,[ring.exterior.coords])
        c=layer_case('06001','bg',[(self.row('060010000011',1),parent),(self.row('060010000012',2),ring)],grid((0,0,10,10),32,1),32,'EPSG:4269')
        paint, child = c['polygons']
        self.assertEqual((paint['id'], child['id'], child['parent_id']), (1, 3, 1))
        p, = c['source_hole_partitions']
        self.assertEqual((p['hole']['id'], p['hole']['source_ring'], p['paint_polygon_ids']), (2, 1, [3]))
        self.assertEqual(set(map(tuple, p['hole']['points'])), set(map(tuple, child['points'])))

    def test_empty_layer(self):
        c=layer_case('06001','block',[],grid((0,0,10,10),32,1),32,'EPSG:4269')
        self.assertEqual(c['polygons'],[]);self.assertEqual(c['source_feature_count'],0)

    def test_invalid_extent(self):
        with self.assertRaises(ValueError):grid((0,0,0,1),32,1)


class RegistryTests(unittest.TestCase):
    def test_unknown_adapter(self):
        with self.assertRaises(ValueError):create_adapter('unknown',{})

    def test_missing_prepared_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileNotFoundError):verify_prepared(d,d,[])
