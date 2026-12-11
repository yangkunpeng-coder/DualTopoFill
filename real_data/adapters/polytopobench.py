"""PolyTopoBench COCO-JSON adapter for DualTopoFill.

Source convention (PolyTopoBench v1.0):
- one COCO annotation is one polygon instance;
- segmentation[0] is the exterior ring;
- segmentation[1:] are interior rings (holes);
- flat [x1,y1,...] coordinates are in 512x512 pixel space;
- rings are closed by repeating their first coordinate pair.

The adapter removes exactly one repeated closing point from each ring and
maps each hole to a HOLE child of its annotation exterior. It does not repair
self-intersections, overlaps, invalid topology, or out-of-range coordinates.
Those are left for the project's validators and are reported as rejections.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from .base import DatasetAdapter

ADAPTER_VERSION = "0.1.0"
DATASET_VERSION = "1.0"
TASKS = (
    "inria/building",
    "deventer/road",
    "deventer/vegetation",
    "deventer/unvegetated",
)
DEVENTER_TASKS = ("deventer/road", "deventer/vegetation", "deventer/unvegetated")
JOINT_CLASS_IDS = {"deventer/road": 1, "deventer/vegetation": 2, "deventer/unvegetated": 3}
UINT32_MAX = (1 << 32) - 1


class AdapterError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def task_path(task: str) -> str:
    return f"{task}/val.json"


def load_task(root: Path, task: str):
    path = root / task_path(task)
    if not path.is_file():
        raise FileNotFoundError(f"Missing PolyTopoBench annotation file: {path}")
    with path.open("r", encoding="utf-8") as stream:
        obj = json.load(stream)
    if not isinstance(obj, dict):
        raise AdapterError(f"{path}: top-level JSON must be an object")
    for key in ("images", "annotations", "categories"):
        if not isinstance(obj.get(key), list):
            raise AdapterError(f"{path}: expected '{key}' to be a list")
    return obj


def _numeric_pair(x, y, context):
    for value in (x, y):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AdapterError(f"{context}: coordinates must be numeric")
        if not math.isfinite(float(value)):
            raise AdapterError(f"{context}: non-finite coordinate")
    return [float(x), float(y)]


def _decode_ring(flat, context):
    if not isinstance(flat, list):
        raise AdapterError(f"{context}: ring must be a flat list")
    if len(flat) % 2:
        raise AdapterError(f"{context}: ring has an odd coordinate count")
    points = [_numeric_pair(flat[i], flat[i + 1], context) for i in range(0, len(flat), 2)]
    closed = len(points) >= 2 and points[0] == points[-1]
    if closed:
        # PolyTopoBench explicitly stores a duplicated closing point.
        # DualTopoFill closes rings implicitly; remove exactly one copy.
        points.pop()
    return points, closed


def _category_name(obj, category_id):
    for category in obj.get("categories", []):
        if category.get("id") == category_id:
            return category.get("name", str(category_id))
    return str(category_id)


def _validate_image_table(images, context):
    ids = set()
    by_id = {}
    for image in images:
        if not isinstance(image, dict):
            raise AdapterError(f"{context}: image entry must be an object")
        image_id = image.get("id")
        if type(image_id) is not int or image_id <= 0 or image_id in ids:
            raise AdapterError(f"{context}: image IDs must be unique positive integers")
        width, height = image.get("width"), image.get("height")
        if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
            raise AdapterError(f"{context}: image {image_id} has invalid width/height")
        ids.add(image_id)
        by_id[image_id] = image
    return by_id


def _group_annotations(obj, task):
    grouped = defaultdict(list)
    seen_ids = set()
    for annotation in obj["annotations"]:
        if not isinstance(annotation, dict):
            raise AdapterError(f"{task}: annotation entry must be an object")
        annotation_id = annotation.get("id")
        image_id = annotation.get("image_id")
        if type(annotation_id) is not int or annotation_id <= 0 or annotation_id in seen_ids:
            raise AdapterError(f"{task}: annotation IDs must be unique positive integers")
        if type(image_id) is not int:
            raise AdapterError(f"{task}: annotation {annotation_id} has invalid image_id")
        seen_ids.add(annotation_id)
        grouped[image_id].append(annotation)
    for rows in grouped.values():
        rows.sort(key=lambda a: a["id"])
    return grouped


def _make_case(task, image, annotations, class_map=None, source_tasks=None, category_objects=None):
    image_id = image["id"]
    polygons = []
    provenance = []
    next_polygon_id = 1
    total_rings = 0
    total_holes = 0
    if class_map is None:
        task_list = [task]
    else:
        task_list = list(source_tasks or ())
    for source_task, annotation in annotations:
        annotation_id = annotation["id"]
        category_id = annotation.get("category_id")
        if type(category_id) is not int or not 0 < category_id < UINT32_MAX:
            raise AdapterError(f"{source_task} image {image_id} annotation {annotation_id}: invalid category_id")
        class_id = class_map[source_task] if class_map is not None else category_id
        segmentation = annotation.get("segmentation")
        if not isinstance(segmentation, list) or not segmentation:
            raise AdapterError(f"{source_task} image {image_id} annotation {annotation_id}: segmentation must contain an exterior ring")
        decoded = []
        for ring_index, flat in enumerate(segmentation):
            points, was_closed = _decode_ring(
                flat, f"{source_task} image {image_id} annotation {annotation_id} ring {ring_index}"
            )
            decoded.append((points, was_closed))
        outer_id = next_polygon_id
        next_polygon_id += 1
        outer_points, outer_closed = decoded[0]
        polygons.append({
            "id": outer_id,
            "parent_id": None,
            "operation": "PAINT",
            "class_id": class_id,
            "points": outer_points,
            "source_task": source_task,
            "source_annotation_id": annotation_id,
            "source_category_id": category_id,
            "source_ring_index": 0,
            "source_ring_closed_in_coco": outer_closed,
        })
        for ring_index, (hole_points, hole_closed) in enumerate(decoded[1:], start=1):
            hole_id = next_polygon_id
            next_polygon_id += 1
            polygons.append({
                "id": hole_id,
                "parent_id": outer_id,
                "operation": "HOLE",
                "class_id": None,
                "points": hole_points,
                "source_task": source_task,
                "source_annotation_id": annotation_id,
                "source_category_id": category_id,
                "source_ring_index": ring_index,
                "source_ring_closed_in_coco": hole_closed,
            })
        provenance.append({
            "task": source_task,
            "annotation_id": annotation_id,
            "category_id": category_id,
            "category_name": _category_name((category_objects or {})[source_task], category_id),
            "ring_count": len(decoded),
            "hole_count": max(0, len(decoded) - 1),
        })
        total_rings += len(decoded)
        total_holes += max(0, len(decoded) - 1)
    task_label = task if task != "deventer/joint" else "deventer/joint"
    case = {
        "case_id": f"polytopobench:{task_label}:val:image-{image_id:06d}",
        "image_width": image["width"],
        "image_height": image["height"],
        "polygons": polygons,
        "source_dataset": "PolyTopoBench",
        "source_dataset_version": DATASET_VERSION,
        "source_split": "val",
        "source_task": task_label,
        "source_tasks": task_list,
        "source_image_id": image_id,
        "source_file_name": image.get("file_name"),
        "source_annotation_count": len(annotations),
        "source_annotation_ids": provenance,
        "source_ring_count": total_rings,
        "source_hole_count": total_holes,
        "coordinate_reference": "pixel coordinates; origin top-left; x right; y down",
        "source_ring_closure": "one duplicated final point removed when equal to first point",
    }
    return case


class PolyTopoBenchAdapter(DatasetAdapter):
    name = "polytopobench"

    def __init__(self, dataset_root):
        self.root = Path(dataset_root).expanduser().resolve()
        self._objects = {}

    def _object(self, task):
        if task not in self._objects:
            self._objects[task] = load_task(self.root, task)
        return self._objects[task]

    def audit_task(self, task):
        obj = self._object(task)
        images_by_id = _validate_image_table(obj["images"], task)
        grouped = _group_annotations(obj, task)
        missing_image_ids = sorted(set(grouped) - set(images_by_id))
        if missing_image_ids:
            raise AdapterError(f"{task}: annotations reference missing image IDs: {missing_image_ids[:10]}")
        ring_count = Counter()
        closure = Counter()
        coordinate_min = [float("inf"), float("inf")]
        coordinate_max = [float("-inf"), float("-inf")]
        nonfinite = 0
        odd_rings = 0
        malformed_rings = 0
        duplicate_consecutive = 0
        for annotation in obj["annotations"]:
            segmentation = annotation.get("segmentation")
            if not isinstance(segmentation, list) or not segmentation:
                malformed_rings += 1
                continue
            ring_count[len(segmentation)] += 1
            for flat in segmentation:
                if not isinstance(flat, list) or len(flat) % 2:
                    odd_rings += 1
                    continue
                points = [(flat[i], flat[i + 1]) for i in range(0, len(flat), 2)]
                closed = len(points) >= 2 and points[0] == points[-1]
                closure["closed" if closed else "open"] += 1
                if closed:
                    points = points[:-1]
                for i, (x, y) in enumerate(points):
                    if (isinstance(x, bool) or isinstance(y, bool) or
                        not isinstance(x, (int, float)) or not isinstance(y, (int, float)) or
                        not math.isfinite(float(x)) or not math.isfinite(float(y))):
                        nonfinite += 1
                        continue
                    coordinate_min[0] = min(coordinate_min[0], float(x))
                    coordinate_min[1] = min(coordinate_min[1], float(y))
                    coordinate_max[0] = max(coordinate_max[0], float(x))
                    coordinate_max[1] = max(coordinate_max[1], float(y))
                    if points and points[i] == points[(i + 1) % len(points)]:
                        duplicate_consecutive += 1
        dims = Counter((im["width"], im["height"]) for im in obj["images"])
        annotations_per_image = [len(grouped.get(image_id, [])) for image_id in images_by_id]
        task_info = self._task_registry().get(task, {})
        val_info = task_info.get("splits", {}).get("val", {})
        annotation_path = self.root / task_path(task)
        actual_hash = sha256_file(annotation_path)
        expected_hash = val_info.get("annotations_sha256")
        image_dir = val_info.get("image_dir")
        return {
            "task": task,
            "annotation_file": task_path(task),
            "annotation_sha256": actual_hash,
            "registry_sha256": expected_hash,
            "registry_hash_match": (actual_hash == expected_hash) if expected_hash else None,
            "image_count": len(obj["images"]),
            "annotation_count": len(obj["annotations"]),
            "images_with_annotations": sum(v > 0 for v in annotations_per_image),
            "empty_image_count": sum(v == 0 for v in annotations_per_image),
            "annotations_per_image_min": min(annotations_per_image) if annotations_per_image else 0,
            "annotations_per_image_max": max(annotations_per_image) if annotations_per_image else 0,
            "dimensions": {f"{w}x{h}": n for (w, h), n in sorted(dims.items())},
            "category": obj["categories"],
            "annotation_ring_count_distribution": {str(k): v for k, v in sorted(ring_count.items())},
            "ring_count_total": sum(k * v for k, v in ring_count.items()),
            "hole_ring_count": sum((k - 1) * v for k, v in ring_count.items()),
            "ring_closure": dict(closure),
            "coordinate_min": coordinate_min if coordinate_min[0] != float("inf") else None,
            "coordinate_max": coordinate_max if coordinate_max[0] != float("-inf") else None,
            "nonfinite_or_non_numeric_coordinate_pairs": nonfinite,
            "odd_or_non_list_rings": odd_rings,
            "annotations_with_missing_or_empty_segmentation": malformed_rings,
            "duplicate_consecutive_vertex_pairs": duplicate_consecutive,
            "missing_image_ids": missing_image_ids,
            "image_directory_present": bool(image_dir and (self.root / image_dir).is_dir()),
            "source_registry_invalid_geometries": val_info.get("invalid_geometries"),
            "categories": obj["categories"],
        }

    def _task_registry(self):
        path = self.root / "tasks.json"
        if not path.is_file():
            return {}
        with path.open("r", encoding="utf-8") as stream:
            return json.load(stream).get("tasks", {})

    def audit(self):
        results = {task: self.audit_task(task) for task in TASKS}
        joint = self.audit_deventer_alignment()
        return {
            "adapter": self.name,
            "adapter_version": ADAPTER_VERSION,
            "dataset": "PolyTopoBench",
            "dataset_version": DATASET_VERSION,
            "dataset_root": str(self.root),
            "tasks": results,
            "deventer_joint_alignment": joint,
            "important_notes": [
                "This audit describes the four downloaded validation annotation JSON files only.",
                "The source image directories are not required for polygon rasterization because image width/height are embedded in COCO JSON.",
                "Source image files are not present unless image_directory_present is true.",
                "This schema audit is not a geometric validity or algorithm correctness result.",
            ],
        }

    def audit_deventer_alignment(self):
        objects = {task: self._object(task) for task in DEVENTER_TASKS}
        maps = {}
        for task, obj in objects.items():
            maps[task] = {im["id"]: im for im in obj["images"]}
        common = set.intersection(*(set(m) for m in maps.values()))
        union = set.union(*(set(m) for m in maps.values()))
        mismatch = []
        for image_id in sorted(common):
            signatures = {
                (m[image_id].get("file_name"), m[image_id].get("width"), m[image_id].get("height"))
                for m in maps.values()
            }
            if len(signatures) != 1:
                mismatch.append(image_id)
        return {
            "image_id_counts": {task: len(m) for task, m in maps.items()},
            "common_image_ids": len(common),
            "union_image_ids": len(union),
            "all_image_ids_identical": common == union,
            "file_name_and_dimensions_match": not mismatch,
            "mismatched_image_ids": mismatch[:50],
            "joint_class_mapping_provisional": JOINT_CLASS_IDS,
            "joint_semantics_frozen": False,
        }

    def iter_task_cases(self, task):
        obj = self._object(task)
        images_by_id = _validate_image_table(obj["images"], task)
        grouped = _group_annotations(obj, task)
        for image_id in sorted(images_by_id):
            image = images_by_id[image_id]
            annotations = [(task, a) for a in grouped.get(image_id, [])]
            yield _make_case(task, image, annotations, category_objects={task: obj})

    def iter_joint_cases(self):
        objects = {task: self._object(task) for task in DEVENTER_TASKS}
        image_maps = {task: _validate_image_table(obj["images"], task) for task, obj in objects.items()}
        grouped = {task: _group_annotations(obj, task) for task, obj in objects.items()}
        common = set.intersection(*(set(m) for m in image_maps.values()))
        union = set.union(*(set(m) for m in image_maps.values()))
        if common != union:
            raise AdapterError("Deventer joint conversion requires identical image ID sets")
        for image_id in sorted(common):
            image_signatures = {
                (image_maps[t][image_id].get("file_name"),
                 image_maps[t][image_id].get("width"),
                 image_maps[t][image_id].get("height"))
                for t in DEVENTER_TASKS
            }
            if len(image_signatures) != 1:
                raise AdapterError(f"Deventer image metadata mismatch at image_id={image_id}")
            image = image_maps[DEVENTER_TASKS[0]][image_id]
            annotations = []
            for task in DEVENTER_TASKS:
                annotations.extend((task, a) for a in grouped[task].get(image_id, []))
            annotations.sort(key=lambda pair: (DEVENTER_TASKS.index(pair[0]), pair[1]["id"]))
            yield _make_case("deventer/joint", image, annotations,
                             class_map=JOINT_CLASS_IDS, source_tasks=DEVENTER_TASKS,
                             category_objects=objects)

    def iter_cases(self, task="all"):
        if task == "all":
            for name in TASKS:
                yield from self.iter_task_cases(name)
        elif task == "deventer/joint":
            yield from self.iter_joint_cases()
        elif task in TASKS:
            yield from self.iter_task_cases(task)
        else:
            raise AdapterError(f"Unknown task '{task}'")

    def convert(self, output_dir, task="all", limit=None):
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        selected = list(TASKS) if task == "all" else [task]
        output_files = []
        for selected_task in selected:
            safe_name = selected_task.replace("/", "_")
            output_path = output_dir / f"{safe_name}_val_candidates.jsonl.gz"
            count = 0
            vertex_count = 0
            annotation_count = 0
            ring_count = 0
            hole_count = 0
            iterator = self.iter_cases(selected_task)
            with output_path.open("wb") as raw:
                with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as gz:
                    with io.TextIOWrapper(gz, encoding="utf-8", newline="\n") as stream:
                        for case in iterator:
                            if limit is not None and count >= limit:
                                break
                            stream.write(json.dumps(case, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
                            stream.write("\n")
                            count += 1
                            vertex_count += sum(len(p["points"]) for p in case["polygons"])
                            annotation_count += case["source_annotation_count"]
                            ring_count += case["source_ring_count"]
                            hole_count += case["source_hole_count"]
            output_files.append({
                "task": selected_task,
                "file": output_path.name,
                "case_count": count,
                "annotation_count": annotation_count,
                "ring_count": ring_count,
                "hole_count": hole_count,
                "vertex_count": vertex_count,
                "sha256": sha256_file(output_path),
                "bytes": output_path.stat().st_size,
                "limited": limit is not None,
            })
        return {
            "adapter_version": ADAPTER_VERSION,
            "dataset": "PolyTopoBench",
            "dataset_version": DATASET_VERSION,
            "source_root": str(self.root),
            "output_dir": str(output_dir.resolve()),
            "conversion_policy": {
                "source_split": "val",
                "image_size": "read from each COCO images[] entry; no resizing",
                "coordinate_transform": "identity; preserve pixel coordinates",
                "ring_closure": "remove exactly one final point if equal to first point",
                "outer_ring": "PAINT with source category_id as class_id (single-task); provisional 1/2/3 mapping for Deventer joint",
                "hole_rings": "HOLE child of the same annotation exterior",
                "cross_annotation_parent_inference": "not inferred; nested independent annotations are left for validator rejection unless source topology explicitly encodes them",
                "geometry_repair": "none",
                "source_mutation": "none",
            },
            "outputs": output_files,
        }


def write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
