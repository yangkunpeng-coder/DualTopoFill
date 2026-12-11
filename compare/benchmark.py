"""Shared case buffers, frozen references, and diagnostic counter bindings."""
import csv
import ctypes as ct
import gzip
import hashlib
import json
import os
from pathlib import Path

from verify import Polygon, Raster, polygons_for, raw_view, FILES

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ('ring_x_pairs polygon_x_pairs polygon_box_pairs segment_tests orientation_calls exact_fallbacks '
          'parent_steps id_comparisons edges_built scan_rows active_edges peak_active_edges vertical_shortcuts '
          'crossing_searches crossing_fallbacks crossing_predicates events sort_comparisons event_groups '
          'candidate_updates tree_comparisons spans pixel_writes clear_writes').split()


class Stats(ct.Structure):
    _fields_ = [(name, ct.c_uint64) for name in FIELDS]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load_library(directory, name):
    filename = f'{name}.dll' if os.name == 'nt' else f'lib{name}.so'
    library = ct.CDLL(str((directory / filename).resolve()))
    signatures = {
        'create': ([ct.POINTER(Polygon), ct.c_size_t, ct.POINTER(Raster)], ct.c_void_p),
        'destroy': ([ct.c_void_p], None), 'validate': ([ct.c_void_p], ct.c_int),
        'scan': ([ct.c_void_p], ct.c_int),
        'end_to_end': ([ct.c_void_p], ct.c_int),
        'workspace_bytes': ([ct.c_void_p], ct.c_size_t),
        'get_stats': ([ct.c_void_p, ct.POINTER(Stats), ct.POINTER(Stats)], None),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(library, 'algorithm_bench_' + name)
        function.argtypes, function.restype = arguments, result
        setattr(library, name, function)
    return library


def data_cases(data, scope):
    with gzip.open(ROOT / 'compare/reference_all_expected.csv.gz', 'rt', encoding='utf-8', newline='') as stream:
        golden = {row['case_id']: row for row in csv.DictReader(stream)}
    manifest = json.loads((data / 'manifest.json').read_text(encoding='utf-8'))
    file_hashes = {entry['path']: entry['sha256'] for entry in manifest['data_files']}
    # 原数据每条记录的规范化哈希与冻结索引双重核对；最终覆盖集合也必须一致。
    seen = set()
    for relative, count in FILES.items():
        if scope == 'stress' and '/stress/' not in relative:
            continue
        if scope == 'fixed' and '/correctness/' not in relative:
            continue
        if sha256((data / relative).read_bytes()) != file_hashes[relative]:
            raise AssertionError(('file hash', relative))
        local_count = 0
        with gzip.open(data / relative, 'rt', encoding='utf-8') as stream:
            for line in stream:
                case = json.loads(line)
                case_id = case['case_id']
                reference = golden[case_id]
                payload = {key: case[key] for key in ('image_width', 'image_height', 'polygons')}
                digest = sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode())
                if (case_id in seen or digest != case['input_sha256'] or digest != reference['input_sha256'] or
                        case['expected_status'] != reference['status'] or
                        (case['image_width'], case['image_height']) != (int(reference['width']), int(reference['height']))):
                    raise AssertionError(('input identity', case_id))
                seen.add(case_id)
                local_count += 1
                yield case, reference
        if local_count != count:
            raise AssertionError(('case count', relative, local_count))
    expected_ids = {case_id for case_id in golden
                    if scope == 'full' or case_id.startswith('D' if scope == 'stress' else 'A')}
    if seen != expected_ids:
        raise AssertionError('incomplete dataset')


def case_buffers(case):
    width, height = case['image_width'], case['image_height']
    polygons, keep = polygons_for(case)
    storage = (ct.c_uint32 * (width * height + 2))()
    raster = Raster(ct.cast(ct.byref(storage, 4), ct.POINTER(ct.c_uint32)), width, height, width, 0)
    return polygons, keep, storage, raster


def check_output(storage, expected, case_id, variant):
    if storage[0] != 0xA5A5A5A5 or storage[-1] != 0xA5A5A5A5:
        raise AssertionError(('guard', case_id, variant))
    raw = raw_view(storage)
    digest = sha256(raw)
    raw.release()
    if digest != expected:
        raise AssertionError(('mask', case_id, variant, digest, expected))


def make_context(library, polygons, raster):
    context = library.create(polygons, len(polygons), ct.byref(raster))
    if not context:
        raise MemoryError('benchmark workspace allocation')
    return context
