"""Native call boundary and correctness checks shared by all datasets."""

import ctypes as ct
import hashlib
import random
import sys
import time
from pathlib import Path

from tools.evaluation_build import library_path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'compare'))
from benchmark import Stats, case_buffers, check_output
from dtf_special import crossing_keys, numeric_cases
from input_types import ERRORS, NONE, Error, Polygon
from verify import (Raster, bind_scan, check_manual, check_numeric, check_workspace_api,
                    polygons_for, raw_view, special)

ALGORITHMS = ('SequentialPolygonFill', 'DualTopoFill')
STEMS = dict(zip(ALGORITHMS, ('sequential_polygon_fill', 'dualtopofill')))
PREFIXES = dict(zip(ALGORITHMS, ('spf', 'dtf')))
GEOMETRY_ERRORS = {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 22, 23, 24, 25}
SENTINEL = 0xA5A5A5A5
SIZE_OUTPUTS = [ct.POINTER(ct.c_size_t)] * 2
SCAN_ARGUMENTS = [ct.c_void_p, ct.POINTER(Raster), ct.c_void_p, ct.c_size_t, ct.POINTER(Error)]
SCAN_COUNTERS = ('edges_built', 'scan_rows', 'active_edges', 'peak_active_edges', 'crossing_searches',
                 'crossing_fallbacks', 'crossing_predicates', 'events', 'sort_comparisons', 'event_groups',
                 'candidate_updates', 'tree_comparisons', 'spans', 'pixel_writes', 'clear_writes')


def binding(library, symbol, arguments):
    fn = getattr(library, symbol)
    fn.argtypes, fn.restype = arguments, ct.c_int
    return fn


def measure(call, arguments):
    start = time.perf_counter_ns()
    status = call(*arguments)
    elapsed = time.perf_counter_ns() - start
    return status, elapsed


def workspace_size(query, *arguments):
    size, alignment = ct.c_size_t(), ct.c_size_t()
    status = query(*arguments, ct.byref(size), ct.byref(alignment))
    if status or not alignment.value or alignment.value & (alignment.value - 1):
        raise RuntimeError(f'Workspace size query failed (status {status}, alignment {alignment.value})')
    return size.value, alignment.value


class Workspace:
    def __init__(self, size, alignment):
        self.size, self.alignment = size, alignment
        self.memory = ct.create_string_buffer(size + alignment - 1) if size else None
        self.address = ct.addressof(self.memory) if self.memory is not None else 0
        self.address += -self.address % alignment


class Output:
    def __init__(self, width, height):
        self.storage = (ct.c_uint32 * (width * height + 2))()
        pixels = ct.cast(ct.byref(self.storage, 4), ct.POINTER(ct.c_uint32))
        self.raster = Raster(pixels, width, height, width, 0)

    def poison(self):
        ct.memset(ct.addressof(self.storage), 0xA5, ct.sizeof(self.storage))

    def raw(self):
        if self.storage[0] != SENTINEL or self.storage[-1] != SENTINEL:
            raise AssertionError('Raster guard modified')
        return raw_view(self.storage)

    def array(self):
        import numpy as np

        return np.frombuffer(self.raw(), dtype='<u4')


def paired_order(rng):
    order = list(ALGORITHMS)
    rng.shuffle(order)
    return order


def error_details(status, error):
    return {
        'status': status,
        'error_code': error.code,
        'error_name': ERRORS[error.code] if 0 <= error.code < len(ERRORS) else 'UNKNOWN',
        'polygon_id': None if error.polygon_id == NONE else error.polygon_id,
        'related_polygon_id': None if error.related_polygon_id == NONE else error.related_polygon_id,
        'point_index': None if error.point_index == ct.c_size_t(-1).value else error.point_index,
    }


def mask_digest(storage, status):
    if storage[0] != SENTINEL or storage[-1] != SENTINEL:
        raise AssertionError('Raster guard modified')
    raw = raw_view(storage)
    if status == 2:
        if raw != b'\xa5' * len(raw):
            raise AssertionError('Rejected input modified the raster')
        return ''
    if status != 0:
        raise AssertionError(f'Unexpected native status {status}')
    return hashlib.sha256(raw).hexdigest()


class PublicLibrary:
    def __init__(self, directory, name):
        self.module = ct.CDLL(str(library_path(directory, STEMS[name] + '_public')))
        self.prefix = PREFIXES[name]
        self.size = binding(self.module, self.prefix + '_workspace_size',
                            [ct.c_size_t] * 3 + SIZE_OUTPUTS)
        self.validate = binding(self.module, self.prefix + '_validate',
                                [ct.POINTER(Polygon), ct.c_size_t, ct.c_size_t, ct.c_size_t,
                                 ct.c_void_p, ct.c_size_t, ct.POINTER(Error)])
        self.rasterize = binding(self.module, self.prefix + '_rasterize',
                                 [ct.POINTER(Polygon), ct.c_size_t, ct.POINTER(Raster),
                                  ct.c_void_p, ct.c_size_t, ct.POINTER(Error)])

    def bind_validated(self):
        self.scan_size = binding(self.module, self.prefix + '_scan_workspace_size',
                                 [ct.c_void_p, *SIZE_OUTPUTS])
        self.scan = binding(self.module, self.prefix + '_rasterize_validated', SCAN_ARGUMENTS)
        self.timed_scan = binding(self.module, 'algorithm_bench_scan_timed',
                                  [*SCAN_ARGUMENTS, ct.POINTER(ct.c_uint64)])
        read_frequency = binding(self.module, 'algorithm_bench_clock_frequency', [ct.POINTER(ct.c_uint64)])
        frequency = ct.c_uint64()
        if read_frequency(ct.byref(frequency)) or not frequency.value:
            raise RuntimeError('Native benchmark clock unavailable')
        self.clock_frequency = frequency.value


class PublicCall:
    def __init__(self, library, polygons, storage, raster, vertices):
        self.library, self.storage, self.error = library, storage, Error()
        self.memory = Workspace(*workspace_size(library.size, len(polygons), vertices, raster.height))
        self.bytes = self.memory.size
        shared = (self.memory.address, self.bytes, ct.byref(self.error))
        self.validation_args = (polygons, len(polygons), raster.width, raster.height, *shared)
        self.raster_args = (polygons, len(polygons), ct.byref(raster), *shared)

    def validate(self):
        status = self.library.validate(*self.validation_args)
        return error_details(status, self.error)

    def run(self, timed):
        # Output initialization and verification are outside the public call interval.
        ct.memset(ct.addressof(self.storage), 0xA5, ct.sizeof(self.storage))
        if timed:
            status, elapsed = measure(self.library.rasterize, self.raster_args)
        else:
            status, elapsed = self.library.rasterize(*self.raster_args), None
        detail = error_details(status, self.error)
        if status not in (0, 2):
            raise RuntimeError(f'Public call failed: {detail}')
        return detail, elapsed, mask_digest(self.storage, status)

class ValidatedCase:
    def __init__(self, case, owner):
        self.width, self.height = case['image_width'], case['image_height']
        self.polygons, self.points = polygons_for(case)
        self.vertices = sum(p.point_count for p in self.polygons)
        self.context, self.error = ct.c_void_p(), Error()
        self.workspace = Workspace(*workspace_size(owner.validation_size, len(self.polygons), self.vertices))
        self.args = (self.polygons, len(self.polygons), self.width, self.height, self.workspace.address,
                     self.workspace.size, ct.byref(self.context), ct.byref(self.error))

    def check_validation(self, status, retained_size):
        admission = error_details(status, self.error)
        if status not in (0, 2) or bool(self.context) != (status == 0):
            raise AssertionError(f'Invalid shared validation result {admission}')
        if status == 2 and admission['error_code'] not in GEOMETRY_ERRORS:
            raise AssertionError(f'Non-geometric rejection {admission}')
        self.retained_bytes = retained_size(self.context)
        if status == 0 and (self.context.value != self.workspace.address or
                            not 0 < self.retained_bytes <= self.workspace.size):
            raise AssertionError('Invalid retained geometry storage')
        if status != 0 and self.retained_bytes:
            raise AssertionError('Rejected validation retained a geometry context')
        return admission

    def memory_prefix(self):
        return ct.string_at(self.workspace.address, self.retained_bytes)


class ScanCall:
    def __init__(self, library, geometry):
        self.library, self.geometry = library, geometry
        self.workspace = Workspace(*workspace_size(library.scan_size, geometry.context))
        self.output = Output(geometry.width, geometry.height)
        self.error, self.ticks = Error(), ct.c_uint64()
        self.args = (geometry.context, ct.byref(self.output.raster), self.workspace.address,
                     self.workspace.size, ct.byref(self.error))
        self.timing_args = (*self.args, ct.byref(self.ticks))

    def run(self, timed=False):
        self.output.poison()
        if timed:
            status = self.library.timed_scan(*self.timing_args)
            ticks = self.ticks.value
            elapsed = ticks * 1e9 / self.library.clock_frequency
        else:
            status = self.library.scan(*self.args)
            elapsed = ticks = None
        self.check(status)
        return elapsed, ticks

    def run_application(self):
        self.output.storage[0] = self.output.storage[-1] = SENTINEL
        status, elapsed = measure(self.library.scan, self.args)
        self.check(status)
        return elapsed

    def check(self, status):
        if status:
            raise AssertionError(f'Public validated scan failed: {error_details(status, self.error)}')


def native_regression(directory):
    audit = library_path(directory, 'dualtopofill_audit')
    public = library_path(directory, 'dualtopofill_public')
    scan = bind_scan(audit)
    check_manual(audit, scan)
    check_numeric(scan)
    check_workspace_api(public, 'dtf')
    check_workspace_api(library_path(directory, 'sequential_polygon_fill_public'), 'spf')
    special(audit, public)
    numeric_cases([scan, bind_scan(public), bind_scan(public, 'algorithm_test_public_rasterize')])
    crossing_keys(audit)


def stats_for_case(count_scan, case, geometry, output, digest, name, frozen):
    scan = Stats()
    output.poison()
    if count_scan(geometry.context, ct.byref(output.raster), ct.byref(scan)):
        raise AssertionError(f'{name} count-instrumented scan failed')
    check_output(output.storage, digest, case['case_id'], name)
    pixels = geometry.width * geometry.height
    baseline = name == ALGORITHMS[0]
    if ((baseline and (scan.clear_writes != pixels or scan.pixel_writes < pixels))
            or (not baseline and (scan.pixel_writes != pixels or scan.clear_writes != 0))):
        raise AssertionError(f'{name} logical write invariant differs for {case["case_id"]}')
    if frozen:
        # These names belong to the immutable TRSB input schema.
        expected = frozen['spf_pixel_writes' if baseline else 'dtf_pixel_writes']
        if scan.pixel_writes != expected or (not baseline and scan.scan_rows != frozen['H']):
            raise AssertionError(f'{name} frozen write counts differ for {case["case_id"]}')
    return {field: getattr(scan, field) for field in SCAN_COUNTERS}


class NativeEvaluation:
    def __init__(self, directory):
        self.libraries = {name: PublicLibrary(directory, name) for name in ALGORITHMS}
        for library in self.libraries.values():
            library.bind_validated()
        common = self.libraries[ALGORITHMS[0]].module
        self.validation_size = binding(common, 'pf_validation_workspace_size', [ct.c_size_t] * 2 + SIZE_OUTPUTS)
        self.validate = binding(common, 'pf_validate_geometry',
                                [ct.POINTER(Polygon), *([ct.c_size_t] * 3), ct.c_void_p, ct.c_size_t,
                                 ct.POINTER(ct.c_void_p), ct.POINTER(Error)])
        self.retained_size = common.pf_validated_geometry_storage_size
        self.retained_size.argtypes, self.retained_size.restype = [ct.c_void_p], ct.c_size_t
        self.counts = {name: binding(ct.CDLL(str(library_path(directory, STEMS[name] + '_counts'))),
                                     'algorithm_bench_count_validated',
                                     [ct.c_void_p, ct.POINTER(Raster), ct.POINTER(Stats)]) for name in ALGORITHMS}
        self.audit = binding(ct.CDLL(str(library_path(directory, 'dualtopofill_audit'))),
                             'algorithm_test_scan_validated',
                             [ct.c_void_p, ct.POINTER(Raster), ct.POINTER(ct.c_size_t)])

    def prepare(self, case, timed=False):
        start = time.perf_counter_ns() if timed else None
        geometry = ValidatedCase(case, self)
        workspace_ns = time.perf_counter_ns() - start if timed else None
        if timed:
            status, validation_ns = measure(self.validate, geometry.args)
        else:
            status, validation_ns = self.validate(*geometry.args), None
        return geometry, geometry.check_validation(status, self.retained_size), workspace_ns, validation_ns

    def verify_pair(self, scans, previous=None):
        baseline, dual = (scans[name].output.raw() for name in ALGORITHMS)
        if baseline != dual:
            raise AssertionError('Public validated raster outputs differ byte for byte')
        digest = hashlib.sha256(baseline).hexdigest()
        if previous is not None and previous != digest:
            raise AssertionError('Repeated public validated scan changed the raster')
        return digest

    def verify_legacy(self, geometry, outcome, scans, diagnostic):
        buffer = Output(geometry.width, geometry.height)
        elapsed = {}
        for name, library in self.libraries.items():
            call = PublicCall(library, geometry.polygons, buffer.storage, buffer.raster, geometry.vertices)
            details, elapsed[name], _ = call.run(diagnostic and bool(scans))
            if details != outcome:
                raise AssertionError(f'{name} legacy API and shared validation disagree: {details} vs {outcome}')
            if scans and buffer.raw() != scans[name].output.raw():
                raise AssertionError(f'{name} legacy and public validated raster outputs differ')
        return elapsed

    def audit_scan(self, geometry, buffer, case_id, digest):
        buffer.poison()
        counters = (ct.c_size_t * 3)()
        status = self.audit(geometry.context, ct.byref(buffer.raster), counters)
        if status or any(counters):
            raise AssertionError(f'DualTopoFill write-order audit failed: {status}, counters={list(counters)}')
        check_output(buffer.storage, digest, case_id, 'DualTopoFill write-order audit')

    def evaluate(self, case, settings, reference, timing, tiger=False):
        geometry, admission, _, _ = self.prepare(case)
        outcomes = {name: admission for name in ALGORITHMS}
        diagnostic = settings['mode'] == 'diagnostic'
        legacy_check = settings['mode'] in ('correctness', 'diagnostic')
        expected_status = 0 if reference and reference.get('expected_status', reference.get('status')) == 'accept' else 2
        if reference and admission['status'] != expected_status:
            raise AssertionError(f'Frozen status differs: {admission}')
        if admission['status'] == 2:
            if legacy_check:
                self.verify_legacy(geometry, admission, None, diagnostic)
            return outcomes, {}, '', {}, {}
        scans = {name: ScanCall(library, geometry) for name, library in self.libraries.items()}
        original_context = geometry.memory_prefix()
        warmup = settings['warmup'] if timing else 0
        repeats = settings['repeats'] if timing else 1
        rng = random.Random(f'{settings["order_seed"]}:{case["case_id"]}')
        measurements = {name: [] for name in ALGORITHMS}
        digest = None
        for index in range(-warmup, repeats):
            for position, name in enumerate(paired_order(rng), 1):
                elapsed, ticks = scans[name].run(timing and index >= 0)
                if index >= 0:
                    measurements[name].append(dict(iteration=index + 1 if timing else None,
                                                   pair_order=position if timing else None,
                                                   raster_ns=elapsed, raster_ticks=ticks))
            digest = self.verify_pair(scans, digest)
        if reference and digest != reference.get('mask_sha256', reference.get('raw_mask_sha256')):
            raise AssertionError(f'Frozen mask differs: {digest}')
        complete = self.verify_legacy(geometry, admission, scans, diagnostic) if legacy_check else {}
        buffer = Output(geometry.width, geometry.height)
        self.audit_scan(geometry, buffer, case['case_id'], digest)
        frozen = reference if reference and 'spf_pixel_writes' in reference else None
        counts = {}
        if timing or frozen or diagnostic:
            counts = {name: stats_for_case(count_scan, case, geometry, buffer, digest, name, frozen)
                      for name, count_scan in self.counts.items()}
        if geometry.memory_prefix() != original_context:
            raise AssertionError('Read-only validated geometry changed during scanning')
        for name, records in measurements.items():
            call = scans[name]
            public_bytes, _ = workspace_size(call.library.size, len(geometry.polygons),
                                             geometry.vertices, geometry.height)
            common = dict(scan_workspace_bytes=call.workspace.size, scan_workspace_alignment=call.workspace.alignment,
                          validation_retained_bytes=geometry.retained_bytes,
                          validation_workspace_bytes=geometry.workspace.size,
                          public_workspace_bytes=public_bytes, public_call_ns=complete.get(name),
                          clock_frequency_hz=call.library.clock_frequency if timing else None)
            for row in records:
                row.update(common)
        masks = {name: call.output.array() for name, call in scans.items()} if tiger else {}
        return outcomes, measurements, digest, masks, counts
