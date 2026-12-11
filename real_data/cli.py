"""Command-line tools for PolyTopoBench -> DualTopoFill."""
from __future__ import annotations

import argparse
import csv
import ctypes as ct
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from real_data.adapters.polytopobench import (
    ADAPTER_VERSION, TASKS, PolyTopoBenchAdapter, sha256_file, write_json,
)

ERROR_NAMES = (
    "NONE", "INVALID_ARGUMENT", "DUPLICATE_POLYGON_ID", "PARENT_NOT_FOUND",
    "PARENT_CYCLE", "ROOT_MUST_PAINT", "OPERATION_NOT_ALTERNATING",
    "TOO_FEW_POINTS", "NULL_POINT_ARRAY", "NONFINITE_COORDINATE",
    "COORDINATE_OUT_OF_RANGE", "DUPLICATE_CONSECUTIVE_POINT", "ZERO_AREA",
    "SELF_INTERSECTION", "CHILD_NOT_STRICTLY_CONTAINED", "UNDECLARED_NESTING",
    "INTERIOR_OVERLAP", "INVALID_RASTER", "STRIDE_TOO_SMALL", "SIZE_OVERFLOW",
    "OUT_OF_MEMORY", "NUMERIC_FORMAT_UNSUPPORTED", "INVALID_OPERATION",
    "INVALID_CLASS_ID", "DUPLICATE_GEOMETRY", "INVALID_POLYGON_ID",
    "INSUFFICIENT_WORKSPACE",
)
STATUS_NAMES = {
    0: "OK", 1: "INVALID_ARGUMENT", 2: "INVALID_GEOMETRY",
    3: "INVALID_RASTER", 4: "OUT_OF_MEMORY", 5: "SIZE_OVERFLOW",
    6: "UNSUPPORTED_NUMERIC_FORMAT", 7: "INSUFFICIENT_WORKSPACE",
}


class Point(ct.Structure):
    _fields_ = [("x", ct.c_double), ("y", ct.c_double)]


class Polygon(ct.Structure):
    _fields_ = [
        ("id", ct.c_uint32), ("parent_id", ct.c_uint32),
        ("operation", ct.c_int), ("class_id", ct.c_uint32),
        ("points", ct.POINTER(Point)), ("point_count", ct.c_size_t),
    ]


class Error(ct.Structure):
    _fields_ = [
        ("code", ct.c_int), ("polygon_id", ct.c_uint32),
        ("related_polygon_id", ct.c_uint32), ("point_index", ct.c_size_t),
    ]


class Raster(ct.Structure):
    _fields_ = [
        ("pixels", ct.POINTER(ct.c_uint32)), ("width", ct.c_size_t),
        ("height", ct.c_size_t), ("stride_pixels", ct.c_size_t),
        ("background_value", ct.c_uint32),
    ]


def open_jsonl(path):
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if line.strip():
                yield line_number, json.loads(line)


def write_jsonl_gz(path, cases):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as gz:
            import io
            with io.TextIOWrapper(gz, encoding="utf-8", newline="\n") as stream:
                for case in cases:
                    stream.write(json.dumps(case, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
                    stream.write("\n")


def digest_obj(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def load_libraries(build_dir):
    # On Windows, GCC/Clang runtime DLLs may live beside the selected compiler.
    # Keep the directory handles alive for the lifetime of the loaded libraries.
    global _DLL_DIRECTORY_HANDLES
    _DLL_DIRECTORY_HANDLES = []
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        for compiler_name in ("clang-cl", "clang", "gcc", "cl"):
            compiler_path = shutil.which(compiler_name)
            if compiler_path:
                try:
                    _DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(str(Path(compiler_path).resolve().parent)))
                except OSError:
                    pass
    build_dir = Path(build_dir).resolve()
    if not build_dir.is_dir():
        raise FileNotFoundError(f"Build directory not found: {build_dir}")

    def locate(stem):
        names = [stem + ".dll", "lib" + stem + ".so", stem + ".so", "lib" + stem + ".dylib"]
        matches = []
        for name in names:
            matches.extend(build_dir.rglob(name))
        if not matches:
            raise FileNotFoundError(f"Could not find {stem} library under {build_dir}; build with `python run.py --build-only` first")
        return sorted(matches, key=lambda p: len(str(p)))[0]

    spf_path = locate("sequential_polygon_fill_bench")
    dtf_path = locate("dualtopofill_audit")
    spf = ct.CDLL(str(spf_path))
    dtf = ct.CDLL(str(dtf_path))
    for lib in (spf, dtf):
        fn = lib.algorithm_test_validate
        fn.argtypes = [ct.POINTER(Polygon), ct.c_size_t, ct.c_size_t, ct.c_size_t, ct.POINTER(Error)]
        fn.restype = ct.c_int
    dtf.algorithm_test_scan.argtypes = [
        ct.POINTER(Polygon), ct.c_size_t, ct.POINTER(Raster), ct.POINTER(Error),
        ct.POINTER(ct.c_size_t),
    ]
    dtf.algorithm_test_scan.restype = ct.c_int
    return spf, dtf, {"spf": str(spf_path), "dtf": str(dtf_path)}


def case_to_abi(case):
    geometry = case["polygons"]
    polygons = (Polygon * len(geometry))()
    keep = []
    for index, item in enumerate(geometry):
        pts = (Point * len(item["points"]))(*(Point(float(x), float(y)) for x, y in item["points"]))
        keep.append(pts)
        parent_id = 0xFFFFFFFF if item["parent_id"] is None else int(item["parent_id"])
        class_id = 0 if item["class_id"] is None else int(item["class_id"])
        operation = {"PAINT": 1, "HOLE": 2}[item["operation"]]
        polygons[index] = Polygon(
            int(item["id"]), parent_id, operation, class_id, pts, len(pts)
        )
    return polygons, keep


def validate_one(fn, case):
    polygons, keep = case_to_abi(case)
    error = Error()
    pointer = polygons if len(polygons) else None
    status = int(fn(pointer, len(polygons), int(case["image_width"]),
                    int(case["image_height"]), ct.byref(error)))
    code = int(error.code)
    return {
        "status": status,
        "status_name": STATUS_NAMES.get(status, f"UNKNOWN_{status}"),
        "error_code": code,
        "error_name": ERROR_NAMES[code] if 0 <= code < len(ERROR_NAMES) else f"UNKNOWN_{code}",
        "polygon_id": int(error.polygon_id),
        "related_polygon_id": int(error.related_polygon_id),
        "point_index": int(error.point_index),
    }


def reference_check(dtf, case):
    # Use the existing independent exact point-in-polygon reference rasterizer.
    sys.path.insert(0, str(PROJECT_ROOT / "compare"))
    from reference_rasterizer import rasterize

    polygons, keep = case_to_abi(case)
    width, height = int(case["image_width"]), int(case["image_height"])
    sentinel = 0xA5A5A5A5
    storage = (ct.c_uint32 * (width * height + 2))()
    ct.memset(ct.addressof(storage), 0xA5, ct.sizeof(storage))
    storage[0] = sentinel
    storage[-1] = sentinel
    ptr = ct.cast(ct.byref(storage, ct.sizeof(ct.c_uint32)), ct.POINTER(ct.c_uint32))
    raster = Raster(ptr, width, height, width, 0)
    error = Error()
    audit = (ct.c_size_t * 3)()
    pointer = polygons if len(polygons) else None
    status = int(dtf.algorithm_test_scan(pointer, len(polygons), ct.byref(raster),
                                   ct.byref(error), audit))
    if status != 0 or any(audit):
        raise RuntimeError(f"DTF reference smoke failed for {case['case_id']}: status={status}, audit={list(audit)}, error={error.code}")
    if storage[0] != sentinel or storage[-1] != sentinel:
        raise RuntimeError(f"DTF reference smoke guard failure: {case['case_id']}")
    actual = list(storage[1:-1])
    expected = list(rasterize(case))
    if actual != expected:
        mismatch = next(i for i, (a, b) in enumerate(zip(actual, expected)) if a != b)
        raise RuntimeError(f"Reference mismatch for {case['case_id']} at pixel {mismatch}: actual={actual[mismatch]} expected={expected[mismatch]}")
    return hashlib.sha256(bytes(memoryview(storage).cast("B")[4:-4])).hexdigest()


def command_audit(args):
    adapter = PolyTopoBenchAdapter(args.root)
    report = adapter.audit()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report["source_files"] = {}
    for rel in ["tasks.json", "README.md", "LICENSE.md"] + [f"{t}/val.json" for t in TASKS]:
        path = Path(args.root) / rel
        if path.is_file():
            report["source_files"][rel] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    write_json(out / "schema_audit.json", report)
    print(json.dumps({
        "status": "PASS_SCHEMA_AUDIT",
        "tasks": {k: {"images": v["image_count"], "annotations": v["annotation_count"],
                      "holes": v["hole_ring_count"], "registry_hash_match": v["registry_hash_match"]}
                  for k, v in report["tasks"].items()},
        "deventer_joint_alignment": report["deventer_joint_alignment"],
        "report": str((out / "schema_audit.json").resolve()),
    }, ensure_ascii=False, indent=2))


def command_convert(args):
    adapter = PolyTopoBenchAdapter(args.root)
    result = adapter.convert(args.out, task=args.task, limit=args.limit)
    result["source_files"] = {}
    for task in ([args.task] if args.task != "all" else list(TASKS)):
        if task == "deventer/joint":
            for source_task in ("deventer/road", "deventer/vegetation", "deventer/unvegetated"):
                path = Path(args.root) / f"{source_task}/val.json"
                result["source_files"][f"{source_task}/val.json"] = sha256_file(path)
        else:
            path = Path(args.root) / f"{task}/val.json"
            result["source_files"][f"{task}/val.json"] = sha256_file(path)
    write_json(Path(args.out) / "conversion_manifest.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def command_validate(args):
    spf, dtf, libraries = load_libraries(args.build_dir)
    output_dir = Path(args.out)
    output_dir.mkdir(parents=True, exist_ok=True)
    accepted_path = output_dir / (Path(args.input).stem.replace(".jsonl", "") + "_accepted.jsonl.gz")
    rejected_path = output_dir / (Path(args.input).stem.replace(".jsonl", "") + "_rejected.jsonl.gz")
    spf_reasons = Counter()
    dtf_reasons = Counter()
    per_task = defaultdict(Counter)
    total = accepted = rejected = disagreement = fatal = 0
    reference_done = defaultdict(int)
    reference_records = []
    with accepted_path.open("wb") as accepted_raw, rejected_path.open("wb") as rejected_raw:
        with gzip.GzipFile(fileobj=accepted_raw, mode="wb", filename="", mtime=0) as accepted_gz, \
             gzip.GzipFile(fileobj=rejected_raw, mode="wb", filename="", mtime=0) as rejected_gz:
            import io
            with io.TextIOWrapper(accepted_gz, encoding="utf-8", newline="\n") as accepted_stream, \
                 io.TextIOWrapper(rejected_gz, encoding="utf-8", newline="\n") as rejected_stream, \
                 (output_dir / "case_validation.csv").open("w", newline="", encoding="utf-8") as csv_stream:
                writer = csv.writer(csv_stream)
                writer.writerow([
                    "case_id", "source_task", "source_image_id", "polygon_count",
                    "spf_status", "spf_error", "spf_polygon_id", "spf_related_polygon_id",
                    "dtf_status", "dtf_error", "dtf_polygon_id", "dtf_related_polygon_id",
                    "decision",
                ])
                for line_number, case in open_jsonl(args.input):
                    total += 1
                    spf_result = validate_one(spf.algorithm_test_validate, case)
                    dtf_result = validate_one(dtf.algorithm_test_validate, case)
                    task = case.get("source_task", "unknown")
                    task_stats = per_task[task]
                    task_stats["total"] += 1
                    if spf_result["status"] not in (0, 2) or dtf_result["status"] not in (0, 2):
                        decision = "VALIDATOR_ERROR"
                        fatal += 1
                        task_stats["validator_error"] += 1
                    elif spf_result["status"] != dtf_result["status"]:
                        decision = "VALIDATOR_DISAGREEMENT"
                        disagreement += 1
                        task_stats["validator_disagreement"] += 1
                    elif spf_result["status"] == 0:
                        decision = "ACCEPT"
                        accepted += 1
                        task_stats["accepted"] += 1
                    else:
                        decision = "REJECT"
                        rejected += 1
                        task_stats["rejected"] += 1
                    spf_reasons[spf_result["error_name"]] += 1
                    dtf_reasons[dtf_result["error_name"]] += 1
                    row = [
                        case["case_id"], task, case.get("source_image_id"),
                        len(case["polygons"]), spf_result["status_name"], spf_result["error_name"],
                        spf_result["polygon_id"], spf_result["related_polygon_id"],
                        dtf_result["status_name"], dtf_result["error_name"],
                        dtf_result["polygon_id"], dtf_result["related_polygon_id"], decision,
                    ]
                    writer.writerow(row)
                    stream = accepted_stream if decision == "ACCEPT" else rejected_stream
                    stream.write(json.dumps(case, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
                    stream.write("\n")
                    if decision == "ACCEPT" and args.reference_samples > 0:
                        if reference_done[task] < args.reference_samples:
                            digest = reference_check(dtf, case)
                            reference_done[task] += 1
                            reference_records.append({"case_id": case["case_id"], "source_task": task, "output_sha256": digest, "status": "PASS"})
                    if total % 100 == 0:
                        print(f"validated {total}: accepted={accepted} rejected={rejected} disagreement={disagreement}", flush=True)
    reason_path = output_dir / "rejection_reasons.csv"
    with reason_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["validator", "error_name", "case_count"])
        for validator, counts in (("SPF", spf_reasons), ("DTF", dtf_reasons)):
            for name, count in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
                writer.writerow([validator, name, count])
    summary = {
        "status": "PASS" if fatal == 0 and disagreement == 0 else "REVIEW_REQUIRED",
        "adapter_version": ADAPTER_VERSION,
        "input_file": str(Path(args.input).resolve()),
        "input_sha256": sha256_file(Path(args.input)),
        "build_dir": str(Path(args.build_dir).resolve()),
        "libraries": libraries,
        "total_cases": total,
        "accepted_cases": accepted,
        "rejected_cases": rejected,
        "validator_disagreement_cases": disagreement,
        "validator_error_cases": fatal,
        "acceptance_rate": (accepted / total) if total else 0.0,
        "per_task": {k: dict(v) for k, v in sorted(per_task.items())},
        "spf_error_counts": dict(spf_reasons),
        "dtf_error_counts": dict(dtf_reasons),
        "independent_reference_smoke": {
            "cases": reference_records,
            "note": "Sample-only check using compare/reference_rasterizer.py against DTF audit scan; not a full-dataset independent reference run.",
        },
        "outputs": {
            "accepted_jsonl_gz": accepted_path.name,
            "rejected_jsonl_gz": rejected_path.name,
            "case_validation_csv": "case_validation.csv",
            "rejection_reasons_csv": "rejection_reasons.csv",
        },
    }
    write_json(output_dir / "validation_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if fatal or disagreement:
        raise SystemExit(2)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_audit = sub.add_parser("audit", help="read-only audit of source COCO JSON schema")
    p_audit.add_argument("--root", required=True, help="E:\\dataset\\PolyTopoBench")
    p_audit.add_argument("--out", required=True)
    p_audit.set_defaults(func=command_audit)

    p_convert = sub.add_parser("convert", help="convert source annotations to canonical JSONL.GZ candidates")
    p_convert.add_argument("--root", required=True)
    p_convert.add_argument("--out", required=True)
    p_convert.add_argument("--task", choices=["all", *TASKS, "deventer/joint"], default="all")
    p_convert.add_argument("--limit", type=int, default=None, help="optional smoke-test case limit per selected task")
    p_convert.set_defaults(func=command_convert)

    p_validate = sub.add_parser("validate", help="validate candidate cases using built SPF and DTF validators")
    p_validate.add_argument("--input", required=True)
    p_validate.add_argument("--build-dir", required=True, help="e.g. build/clang or build/gcc")
    p_validate.add_argument("--out", required=True)
    p_validate.add_argument("--reference-samples", type=int, default=1,
                            help="independent DTF/reference-rasterizer sample count per source task (default: 1)")
    p_validate.set_defaults(func=command_validate)
    return parser


def main():
    args = build_parser().parse_args()
    if getattr(args, "limit", None) is not None and args.limit < 1:
        raise SystemExit("--limit must be positive")
    if getattr(args, "reference_samples", 0) < 0:
        raise SystemExit("--reference-samples cannot be negative")
    args.func(args)


if __name__ == "__main__":
    main()
