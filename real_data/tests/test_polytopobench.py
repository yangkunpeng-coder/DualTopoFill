import json
import tempfile
import unittest
from pathlib import Path

from real_data.adapters.polytopobench import PolyTopoBenchAdapter


class PolyTopoBenchAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "inria/building").mkdir(parents=True)
        obj = {
            "info": {"polytopobench_version": "1.0"},
            "images": [
                {"id": 1, "file_name": "sample.tif", "width": 8, "height": 8},
                {"id": 2, "file_name": "empty.tif", "width": 8, "height": 8},
            ],
            "categories": [{"id": 100, "name": "building"}],
            "annotations": [{
                "id": 10, "image_id": 1, "category_id": 100,
                "segmentation": [
                    [0, 0, 7, 0, 7, 7, 0, 7, 0, 0],
                    [2, 2, 4, 2, 4, 4, 2, 4, 2, 2],
                ],
            }],
        }
        (self.root / "inria/building/val.json").write_text(json.dumps(obj), encoding="utf-8")
        self.adapter = PolyTopoBenchAdapter(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_outer_and_hole_mapping(self):
        cases = list(self.adapter.iter_task_cases("inria/building"))
        self.assertEqual(len(cases), 2)
        first = cases[0]
        self.assertEqual(first["source_image_id"], 1)
        self.assertEqual(len(first["polygons"]), 2)
        outer, hole = first["polygons"]
        self.assertEqual(outer["operation"], "PAINT")
        self.assertEqual(outer["class_id"], 100)
        self.assertIsNone(outer["parent_id"])
        self.assertEqual(hole["operation"], "HOLE")
        self.assertEqual(hole["parent_id"], outer["id"])
        self.assertEqual(len(outer["points"]), 4)
        self.assertEqual(len(hole["points"]), 4)
        self.assertTrue(outer["source_ring_closed_in_coco"])
        self.assertTrue(hole["source_ring_closed_in_coco"])

    def test_empty_images_are_preserved(self):
        cases = list(self.adapter.iter_task_cases("inria/building"))
        self.assertEqual(cases[1]["source_image_id"], 2)
        self.assertEqual(cases[1]["polygons"], [])

    def test_no_silent_repair_of_odd_ring(self):
        obj_path = self.root / "inria/building/val.json"
        obj = json.loads(obj_path.read_text(encoding="utf-8"))
        obj["annotations"][0]["segmentation"][0] = [0, 0, 7, 0, 7]
        obj_path.write_text(json.dumps(obj), encoding="utf-8")
        adapter = PolyTopoBenchAdapter(self.root)
        with self.assertRaises(ValueError):
            list(adapter.iter_task_cases("inria/building"))

    def test_deventer_joint_mapping_requires_aligned_images(self):
        tasks = ("road", "vegetation", "unvegetated")
        for name in tasks:
            directory = self.root / "deventer" / name
            directory.mkdir(parents=True, exist_ok=True)
            obj = {
                "images": [{"id": 1, "file_name": "same.png", "width": 8, "height": 8}],
                "categories": [{"id": 100, "name": name}],
                "annotations": [{
                    "id": 1, "image_id": 1, "category_id": 100,
                    "segmentation": [[1, 1, 6, 1, 6, 6, 1, 6, 1, 1]],
                }],
            }
            (directory / "val.json").write_text(json.dumps(obj), encoding="utf-8")
        adapter = PolyTopoBenchAdapter(self.root)
        audit = adapter.audit_deventer_alignment()
        self.assertTrue(audit["all_image_ids_identical"])
        self.assertTrue(audit["file_name_and_dimensions_match"])
        case = next(adapter.iter_joint_cases())
        self.assertEqual(len(case["polygons"]), 3)
        self.assertEqual(
            [p["class_id"] for p in case["polygons"]],
            [1, 2, 3],
        )
        self.assertEqual(case["source_task"], "deventer/joint")


if __name__ == "__main__":
    unittest.main()
