"""Compare preserved native libraries on identical inputs and raster buffers."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import ctypes as ct
import json
import math
import os
from pathlib import Path
import random
import sys
from threading import Barrier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.config_loader import load_config
from tools.evaluation_build import library_path
from tools.evaluation_inputs import poly_inputs, synthetic_inputs
from tools.evaluation_native import (ALGORITHMS, PREFIXES, STEMS, Error, Polygon, PublicCall,
                                     PublicLibrary, Raster, binding, case_buffers, error_details,
                                     mask_digest, raw_view)


def ring(identifier, points, parent=None, operation='PAINT'):
    return dict(id=identifier, parent_id=parent, operation=operation, class_id=identifier, points=points)


def rectangle(identifier, bounds, parent=None, operation='PAINT'):
    x0, y0, x1, y1 = bounds
    return ring(identifier, [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], parent, operation)


def fixture(name, polygons):
    return dict(case_id=name, image_width=16, image_height=16, polygons=polygons)


def targeted():
    outer = rectangle(1, (0, 0, 10, 10))
    triangle = ring(2, [[0, 0], [10, 0], [0, 10]], 1)
    repeated_ancestor = rectangle(3, (0, 0, 10, 10), 2)
    yield fixture('coincident-ancestor-and-invalid-parent', [triangle, outer, repeated_ancestor]), 2
    yield fixture('empty', []), 0
    yield fixture('paint-coincident-edges', [outer, rectangle(2, (0, 0, 4, 4), 1),
                                            rectangle(3, (0, 0, 2, 2), 2)]), 0
    yield fixture('paint-vertex-contact', [outer, ring(2, [[0, 0], [4, 2], [2, 4]], 1)]), 0
    yield fixture('hole-touches-parent', [outer, rectangle(2, (0, 1, 4, 4), 1, 'HOLE')]), 2
    yield fixture('hole-vertex-touches-parent', [outer, ring(2, [[0, 0], [4, 2], [2, 4]], 1, 'HOLE')]), 2
    yield fixture('nested-hole-and-island', [outer, rectangle(2, (1, 1, 9, 9), 1, 'HOLE'),
                                            rectangle(3, (1, 1, 4, 4), 2)]), 0
    yield fixture('separate-shared-boundary', [outer, rectangle(2, (10, 0, 12, 10))]), 0
    yield fixture('redundant-collinear-vertex', [ring(1, [[0, 0], [2, 0], [4, 0], [4, 4], [0, 4]])]), 0
    yield fixture('zero-area', [ring(1, [[0, 0], [2, 0], [4, 0]])]), 2
    yield fixture('self-intersection', [ring(1, [[0, 0], [4, 4], [0, 4], [4, 0]])]), 2
    yield fixture('cyclic-parents', [dict(outer, parent_id=2), rectangle(2, (1, 1, 3, 3), 1)]), 2
    yield fixture('missing-parent', [dict(outer, parent_id=3)]), 2
    yield fixture('undeclared-nesting', [outer, rectangle(2, (1, 1, 3, 3))]), 2
    yield fixture('interior-overlap', [outer, rectangle(2, (8, 8, 11, 11))]), 2
    yield fixture('invalid-id', [dict(outer, id=0)]), 2
    yield fixture('root-hole', [dict(outer, operation='HOLE')]), 2
    yield fixture('negative-coordinate', [ring(1, [[-1, 0], [3, 1], [1, 3]])]), 2
    yield fixture('point-count-below-three', [ring(1, [[0, 0], [4, 4]])]), 2
    for name, coordinate in [('nan', math.nan), ('positive-infinity', math.inf), ('negative-infinity', -math.inf)]:
        yield fixture(name, [ring(1, [[0, 0], [4, 0], [1, coordinate]])]), 2
    low = math.nextafter(0.5, 0.0)
    high = math.nextafter(0.5, 1.0)
    yield fixture('one-ulp-separated', [rectangle(1, (0, 0, low, 2)), rectangle(2, (high, 0, 2, 2))]), 0
    yield fixture('one-ulp-overlap', [rectangle(1, (0, 0, high, 2)), rectangle(2, (low, 0, 2, 2))]), 2
    yield fixture('subnormal-ring', [ring(1, [[0.0, 0.0], [math.ulp(0.0), 0.0], [0.0, math.ulp(0.0)]])]), 0

    rng = random.Random(20261206)
    for index in range(2048):
        x0, y0 = rng.randrange(5), rng.randrange(5)
        x1, y1 = x0 + rng.randrange(5, 11), y0 + rng.randrange(5, 11)
        polys = [rectangle(1, (x0, y0, x1, y1))]
        first = (rng.randrange(x0, x1 - 1), rng.randrange(y0, y1 - 1))
        last = (rng.randrange(first[0] + 1, x1 + 1), rng.randrange(first[1] + 1, y1 + 1))
        polys.append(rectangle(2, (*first, *last), 1, rng.choice(('PAINT', 'HOLE'))))
        if rng.randrange(2):
            pts = [[rng.randrange(x0, x1 + 1), rng.randrange(y0, y1 + 1)] for _ in range(3)]
            polys.append(ring(3, pts, rng.choice((None, 1, 2))))
        if rng.randrange(2):
            left, right = sorted(rng.sample(range(16), 2))
            top, bottom = sorted(rng.sample(range(16), 2))
            polys.append(rectangle(4, (left, top, right, bottom), rng.choice((None, 1))))
        if rng.randrange(2):
            for polygon in polys:
                xy = polygon['points']
                start = rng.randrange(len(xy))
                polygon['points'] = xy[start:] + xy[:start]
                if rng.randrange(2):
                    polygon['points'].reverse()
        rng.shuffle(polys)
        yield fixture(f'generated-{index:04}', polys), None


def open_libraries(directory, stack):
    if os.name == 'nt':
        cache = (directory / 'CMakeCache.txt').read_text(encoding='utf-8')
        compiler = next(line.split('=', 1)[1] for line in cache.splitlines() if line.startswith('CMAKE_C_COMPILER:'))
        stack.enter_context(os.add_dll_directory(str(Path(compiler).parent)))
    return {name: PublicLibrary(directory, name) for name in ALGORITHMS}


def public_result(library, polygons, storage, raster, vertices):
    call = PublicCall(library, polygons, storage, raster, vertices)
    validation = call.validate()
    outcome, _, digest = call.run(timed=False)
    if validation != outcome:
        raise AssertionError(f'Complete call and validate disagree: {validation} vs {outcome}')
    return outcome, digest, call.bytes


SIZE_OUTPUTS = [ct.POINTER(ct.c_size_t)] * 2


def workspace(query, *arguments):
    size, alignment = ct.c_size_t(), ct.c_size_t()
    if query(*arguments, ct.byref(size), ct.byref(alignment)):
        raise AssertionError('Workspace size query failed')
    buffer = ct.create_string_buffer(size.value + alignment.value - 1)
    offset = -ct.addressof(buffer) % alignment.value
    address = ct.byref(buffer, offset) if size.value else None
    return buffer, address, size.value


class SharedAPI:
    def __init__(self, directory):
        modules = {name: ct.CDLL(str(library_path(directory, STEMS[name] + '_public'))) for name in ALGORITHMS}
        common = modules[ALGORITHMS[1]]
        self.size = binding(common, 'pf_validation_workspace_size', [ct.c_size_t] * 2 + SIZE_OUTPUTS)
        self.validate = binding(common, 'pf_validate_geometry', [
            ct.POINTER(Polygon), ct.c_size_t, ct.c_size_t, ct.c_size_t, ct.c_void_p, ct.c_size_t,
            ct.POINTER(ct.c_void_p), ct.POINTER(Error),
        ])
        self.retained = common.pf_validated_geometry_storage_size
        self.retained.argtypes, self.retained.restype = [ct.c_void_p], ct.c_size_t
        self.scan_sizes = {name: binding(module, PREFIXES[name] + '_scan_workspace_size',
                                         [ct.c_void_p] + SIZE_OUTPUTS) for name, module in modules.items()}
        self.scans = {name: binding(module, PREFIXES[name] + '_rasterize_validated',
                                    [ct.c_void_p, ct.POINTER(Raster), ct.c_void_p, ct.c_size_t, ct.POINTER(Error)])
                      for name, module in modules.items()}

    def validated(self, polygons, raster, vertices):
        owner, address, size = workspace(self.size, len(polygons), vertices)
        token, error = ct.c_void_p(), Error()
        status = self.validate(polygons, len(polygons), raster.width, raster.height,
                               address, size, ct.byref(token), ct.byref(error))
        if bool(token) != (status == 0):
            raise AssertionError('Validation status and returned context disagree')
        return error_details(status, error), token, owner, address, size

    def scan(self, name, token, raster, storage):
        owner, address, size = workspace(self.scan_sizes[name], token)
        error = Error()
        ct.memset(ct.addressof(storage), 0xA5, ct.sizeof(storage))
        status = self.scans[name](token, ct.byref(raster), address, size, ct.byref(error))
        if status != 0:
            raise AssertionError(f'{name} validated scan failed: {error_details(status, error)}')
        mask_digest(storage, status)
        return size

    def check_concurrent_scans(self):
        case = fixture('two-concurrent-scans', [rectangle(1, (0, 0, 13, 13)),
                                                rectangle(2, (2, 2, 11, 11), 1, 'HOLE')])
        polygons, keep, sequential_pixels, sequential = case_buffers(case)
        other_polygons, other_keep, dual_pixels, dual = case_buffers(case)
        outcome, token, owner, address, capacity = self.validated(polygons, sequential, 8)
        if outcome['status'] != 0:
            raise AssertionError(outcome)
        before = ct.string_at(address, capacity)
        barrier = Barrier(2, timeout=10)

        def run(name, raster, storage):
            for _ in range(16):
                barrier.wait()
                self.scan(name, token, raster, storage)
            return raw_view(storage).tobytes()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(run, ALGORITHMS[0], sequential, sequential_pixels)
            second = pool.submit(run, ALGORITHMS[1], dual, dual_pixels)
            if first.result() != second.result() or ct.string_at(address, capacity) != before:
                raise AssertionError('Concurrent scans differ or modified the validation workspace')
        print('Concurrent scans with one read-only context: PASS (16 pairs)', flush=True)


def compare(groups, baseline, candidate, shared):
    totals = defaultdict(Counter)
    diagnostic_kinds, diagnostic_examples = Counter(), {}
    workspace_samples = {}
    errors = []
    for group, entries in groups:
        for case, expected, digest in entries:
            cid = case['case_id']
            totals[group]['cases'] += 1
            polygons, keep, storage, raster = case_buffers(case)
            vertices = sum(p.point_count for p in polygons)
            base = {}
            first_mask = None
            sizes = {}
            for name, library in baseline.items():
                outcome, actual_digest, size = public_result(library, polygons, storage, raster, vertices)
                base[name] = outcome
                status = outcome['status']
                saved = raw_view(storage).tobytes() if status == 0 else None
                if (expected is not None and expected != status) or (digest and digest != actual_digest):
                    errors.append(dict(case_id=cid, reason='reference', algorithm=name, outcome=outcome))
                if first_mask is None:
                    first_mask = saved
                elif saved is not None and saved != first_mask:
                    errors.append(dict(case_id=cid, reason='old_raster_bytes_differ', algorithm=name))
                if candidate:
                    new_outcome, _, new_size = public_result(candidate[name], polygons, storage, raster, vertices)
                    sizes[name] = dict(old_complete_call_bytes=size, new_complete_call_bytes=new_size)
                    if new_outcome['status'] != status:
                        errors.append(dict(case_id=cid, reason='new_admission_differs', algorithm=name,
                                           original=outcome, candidate=new_outcome))
                    elif status == 0 and raw_view(storage) != saved:
                        errors.append(dict(case_id=cid, reason='new_raster_bytes_differ', algorithm=name))
                    elif status == 0:
                        totals[group][f'{name}_raster_bytes_matched'] += 1
                    elif new_outcome != outcome:
                        totals[group][f'{name}_diagnostic_differences'] += 1
            first, second = base.values()
            if shared:
                outcome, token, owner, _, validation_bytes = shared.validated(polygons, raster, vertices)
                if outcome['status'] != first['status'] or outcome['status'] != second['status']:
                    errors.append(dict(case_id=cid, reason='shared_admission_differs', original=base, shared=outcome))
                elif token:
                    for name in ALGORITHMS:
                        sizes[name]['scan_only_bytes'] = shared.scan(name, token, raster, storage)
                        if raw_view(storage) != first_mask:
                            errors.append(dict(case_id=cid, reason='shared_raster_bytes_differ', algorithm=name))
                        else:
                            totals[group][f'{name}_shared_raster_bytes_matched'] += 1
                    if cid in ('empty', 'nested-hole-and-island'):
                        workspace_samples[cid] = dict(validation_bytes=validation_bytes,
                                                       retained_bytes=shared.retained(token), algorithms=sizes)
                else:
                    totals[group]['shared_rejected'] += 1
            if first['status'] != second['status']:
                errors.append(dict(case_id=cid, reason='old_admission_differs', algorithms=base,
                                   input=repr(case)))
            elif first['status'] == 0:
                totals[group]['accepted'] += 1
            else:
                totals[group]['rejected'] += 1
                if first != second:
                    totals[group]['diagnostic_differences'] += 1
                    key = f'{first["error_name"]} / {second["error_name"]}'
                    diagnostic_kinds[key] += 1
                    diagnostic_examples.setdefault(key, dict(case_id=cid, algorithms=base, input=repr(case)))
        print(group, dict(totals[group]), flush=True)
    return dict(status='FAIL' if errors else 'PASS', groups=totals, errors=errors, workspace=workspace_samples,
                baseline_diagnostic_kinds=diagnostic_kinds, baseline_diagnostic_examples=diagnostic_examples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--config', type=Path, default=ROOT / 'config/benchmark.local.toml')
    parser.add_argument('--datasets', nargs='+', choices=('targeted', 'synthetic', 'polytopobench'),
                        default=('targeted', 'synthetic', 'polytopobench'))
    args = parser.parse_args()
    settings = load_config(args.config)['datasets']
    with ExitStack() as stack:
        baseline = open_libraries(args.baseline, stack)
        candidate = open_libraries(args.candidate, stack) if args.candidate else None
        shared = SharedAPI(args.candidate) if args.candidate else None
        groups = []
        if 'targeted' in args.datasets:
            groups.append(('targeted', [(case, status, None) for case, status in targeted()]))
        if 'synthetic' in args.datasets:
            batches, _, _ = synthetic_inputs(settings['synthetic'])
            groups.append(('synthetic', [(case, 0 if ref['expected_status'] == 'accept' else 2, ref.get('mask_sha256'))
                                         for _, _, batch in batches for case, ref in batch]))
        if 'polytopobench' in args.datasets:
            batches, _, _ = poly_inputs(settings['polytopobench'])
            groups.extend((task, [(case, None, None) for case, _ in batch]) for _, task, batch in batches)
        report = compare(groups, baseline, candidate, shared)
        if shared:
            shared.check_concurrent_scans()
    report.update(baseline=str(args.baseline.resolve()), candidate=str(args.candidate.resolve()) if args.candidate else None)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write('\n')
    print(report['status'], args.output, flush=True)
    return int(report['status'] != 'PASS')


if __name__ == '__main__':
    raise SystemExit(main())
