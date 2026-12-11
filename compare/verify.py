"""全局扫描审计及公共接口回归。"""
import ctypes as ct
import math
import random
import sys
from array import array
from pathlib import Path

from input_types import Point, Polygon, Error, NONE, FILES, bind, uint32
import reference_checks


class Raster(ct.Structure):
    _fields_ = [('pixels', ct.POINTER(ct.c_uint32)), ('width', ct.c_size_t),
                ('height', ct.c_size_t), ('stride_pixels', ct.c_size_t),
                ('background_value', ct.c_uint32)]


def bind_scan(path, symbol='algorithm_test_scan'):
    lib = ct.CDLL(str(Path(path).resolve()))
    fn = getattr(lib, symbol)
    fn.argtypes = [ct.POINTER(Polygon), ct.c_size_t, ct.POINTER(Raster),
                   ct.POINTER(Error), ct.POINTER(ct.c_size_t)]
    fn.restype = ct.c_int
    return fn


def polygons_for(c):
    polygons = (Polygon * len(c['polygons']))()
    keep = []
    for i, p in enumerate(c['polygons']):
        points = (Point * len(p['points']))(*(Point(*xy) for xy in p['points']))
        keep.append(points)
        parent = NONE if p['parent_id'] is None else uint32(p['parent_id'])
        label = 0 if p['class_id'] is None else uint32(p['class_id'])
        polygons[i] = Polygon(uint32(p['id']), parent, {'PAINT': 1, 'HOLE': 2}.get(p['operation'], 0),
                              label, points, len(points))
    return polygons, keep


def run_scan(fn, c, expected=0, pad=0, initialize=False):
    w, h = c['image_width'], c['image_height']
    stride = w + pad
    polys, keep = polygons_for(c)
    storage = (ct.c_uint32 * (stride * h + 2))()
    sentinel = 0xA5A5A5A5
    if expected != 0 or initialize or pad:
        ct.memset(ct.addressof(storage), 0xA5, ct.sizeof(storage))
    storage[0] = storage[len(storage) - 1] = sentinel
    unchanged_bytes = ct.string_at(ct.addressof(storage), ct.sizeof(storage)) if expected != 0 else None
    ptr = ct.cast(ct.byref(storage, 4), ct.POINTER(ct.c_uint32))
    raster = Raster(ptr, w, h, stride, 0)
    audit = (ct.c_size_t * 3)()
    error = Error()
    status = fn(polys, len(polys), ct.byref(raster), ct.byref(error), audit)
    if status != expected or any(audit):
        raise AssertionError((c.get('case_id'), status, expected, error.code, list(audit)))
    if storage[0] != sentinel or storage[len(storage) - 1] != sentinel:
        raise AssertionError('output guard modified')
    if expected != 0:
        if ct.string_at(ct.addressof(storage), ct.sizeof(storage)) != unchanged_bytes:
            raise AssertionError('invalid input modified output')
        return None
    if pad:
        for y in range(h):
            if any(storage[1+y*stride+x] != sentinel for x in range(w, stride)):
                raise AssertionError('padding modified')
        return [storage[1+y*stride+x] for y in range(h) for x in range(w)]
    return storage


def raw_view(storage):
    view = memoryview(storage).cast('B')[4:-4]
    if sys.byteorder == 'little':
        return view
    converted = array('I')
    converted.frombytes(view)
    converted.byteswap()
    return memoryview(converted).cast('B')


def check_manual(path, fn):
    original = reference_checks.rasterize
    try:
        reference_checks.rasterize = lambda c: run_scan(fn, c, pad=3, initialize=True)
        reference_checks.manual(bind(path))
    finally:
        reference_checks.rasterize = original


def check_numeric(fn):
    # 固定种子、严格有理数参考，专门覆盖近半整数交点、斜边和次正规坐标。
    rng = random.Random(0x50434611)
    low = [0.0, math.ulp(0.0), math.nextafter(0.5, 0.0), 0.5, math.nextafter(0.5, 1.0)]
    mid = [math.nextafter(2.5, 0.0), 2.5, math.nextafter(2.5, 3.0)]
    high = [math.nextafter(4.5, 4.0), 4.5, math.nextafter(4.5, 5.0), 5.0]
    for i in range(128):
        points = [[rng.choice(low), rng.choice(low)], [rng.choice(high), rng.choice(mid)],
                  [rng.choice(mid), rng.choice(high)]]
        if i % 2:
            points = [[y, x] for x, y in reversed(points)]
        polygon = dict(id=1, parent_id=None, operation='PAINT', class_id=NONE, points=points)
        c = reference_checks.case([polygon], 5, 5)
        expected = [reference_checks.fraction_pixel(c, x, y) for y in range(5) for x in range(5)]
        if run_scan(fn, c, pad=2, initialize=True) != expected:
            raise AssertionError(('numeric triangle', i, points))
    print('Exact numeric triangles: PASS (128 cases, 3200 pixels)', flush=True)


def check_workspace_api(library_path, api_prefix):
    lib = ct.CDLL(str(Path(library_path).resolve()))
    size_fn = getattr(lib, api_prefix + '_workspace_size')
    size_fn.argtypes = [ct.c_size_t, ct.c_size_t, ct.c_size_t,
                        ct.POINTER(ct.c_size_t), ct.POINTER(ct.c_size_t)]
    size_fn.restype = ct.c_int
    validate_fn = getattr(lib, api_prefix + '_validate')
    validate_fn.argtypes = [ct.POINTER(Polygon), ct.c_size_t, ct.c_size_t, ct.c_size_t,
                            ct.c_void_p, ct.c_size_t, ct.POINTER(Error)]
    validate_fn.restype = ct.c_int
    rasterize_fn = getattr(lib, api_prefix + '_rasterize')
    rasterize_fn.argtypes = [ct.POINTER(Polygon), ct.c_size_t, ct.POINTER(Raster),
                             ct.c_void_p, ct.c_size_t, ct.POINTER(Error)]
    rasterize_fn.restype = ct.c_int

    case_data = reference_checks.case([
        dict(id=1, parent_id=None, operation='PAINT', class_id=1,
             points=[[0, 0], [4, 0], [4, 4], [0, 4]]),
        dict(id=2, parent_id=1, operation='HOLE', class_id=None,
             points=[[1, 1], [3, 1], [3, 3], [1, 3]]),
    ], 4, 4)
    polygons, keep = polygons_for(case_data)
    total_vertices = sum(p.point_count for p in polygons)
    required = ct.c_size_t()
    alignment = ct.c_size_t()
    if size_fn(len(polygons), total_vertices, 4, ct.byref(required), ct.byref(alignment)) != 0:
        raise AssertionError('workspace size query failed')
    if required.value == 0 or alignment.value == 0:
        raise AssertionError('workspace query returned an empty layout')

    raw = ct.create_string_buffer(required.value + alignment.value)
    aligned_address = (ct.addressof(raw) + alignment.value - 1) // alignment.value * alignment.value
    workspace = ct.c_void_p(aligned_address)
    error = Error()
    if validate_fn(polygons, len(polygons), 4, 4, workspace, required.value,
                   ct.byref(error)) != 0:
        raise AssertionError(('workspace validate', error.code))
    if validate_fn(polygons, len(polygons), 4, 4, workspace, required.value - 1,
                   ct.byref(error)) != 7:
        raise AssertionError(('insufficient validation workspace', error.code))
    if alignment.value > 1 and validate_fn(
            polygons, len(polygons), 4, 4, ct.c_void_p(aligned_address + 1),
            required.value, ct.byref(error)) != 1:
        raise AssertionError(('misaligned workspace', error.code))

    pixels = (ct.c_uint32 * 16)(*([0x12345678] * 16))
    raster = Raster(pixels, 4, 4, 4, 0)
    before = bytes(pixels)
    if rasterize_fn(polygons, len(polygons), ct.byref(raster), workspace,
                    required.value - 1, ct.byref(error)) != 7:
        raise AssertionError(('insufficient raster workspace', error.code))
    if bytes(pixels) != before:
        raise AssertionError('insufficient workspace modified output')
    if rasterize_fn(polygons, len(polygons), ct.byref(raster), workspace,
                    required.value, ct.byref(error)) != 0:
        raise AssertionError(('public rasterize', error.code))
    expected = [1, 1, 1, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1, 1, 1, 1]
    if list(pixels) != expected:
        raise AssertionError(('public workspace raster', list(pixels), expected))

    overflow_size = ct.c_size_t()
    overflow_alignment = ct.c_size_t()
    if size_fn(ct.c_size_t(-1).value, 0, 1, ct.byref(overflow_size),
               ct.byref(overflow_alignment)) != 5:
        raise AssertionError('polygon-count workspace overflow was not rejected')
    if size_fn(0, ct.c_size_t(-1).value, 1, ct.byref(overflow_size),
               ct.byref(overflow_alignment)) != 5:
        raise AssertionError('vertex-count workspace overflow was not rejected')

    empty_points_polygon = (Polygon * 1)(Polygon(3, 0xFFFFFFFF, 1, 1, None, 0))
    empty_workspace_size = ct.c_size_t()
    empty_alignment = ct.c_size_t()
    if size_fn(1, 0, 4, ct.byref(empty_workspace_size), ct.byref(empty_alignment)) != 0:
        raise AssertionError('zero-vertex workspace query failed')
    empty_raw = ct.create_string_buffer(empty_workspace_size.value + empty_alignment.value)
    empty_address = (ct.addressof(empty_raw) + empty_alignment.value - 1) // empty_alignment.value * empty_alignment.value
    if validate_fn(empty_points_polygon, 1, 4, 4, ct.c_void_p(empty_address),
                   empty_workspace_size.value, ct.byref(error)) != 2 or error.code != 7:
        raise AssertionError(('zero-vertex polygon must report TOO_FEW_POINTS', error.code))
    print('Public workspace contract: PASS (query, alignment, capacity, atomic failure, empty geometry)', flush=True)


from reference_checks import case, fraction_pixel, reversed_case, rect

def special(audit, release):
    rng = random.Random(20261128)
    functions = [bind_scan(audit), bind_scan(release), bind_scan(release, 'algorithm_test_public_rasterize')]
    cases = []
    for index in range(32):
        # 多层共享水平边及同列奇偶变化；深度优先级高于 ID。
        polygons = [rect(1000, 1, 0, .5, 24, 10)]
        for depth in range(1, 9):
            polygons.append(rect(1000-depth, depth+1, depth*.5, .5, 24-depth*.5,
                                 10-depth*.5, 1001-depth))
        rng.shuffle(polygons)
        cases.append(case(polygons, 24, 10))
        # 非嵌套的斜边、共享半像素顶点、同一整数列多事件。
        polygons = []
        for polygon_index in range(10):
            left = 2*polygon_index + .5
            polygons.append(dict(id=100-polygon_index, class_id=polygon_index+1, parent_id=None,
                                 operation='PAINT', points=[[left, .5], [left+1.25,.5],
                                 [left+1.5,9.5], [left+.25,9.5]]))
        rng.shuffle(polygons)
        cases.append(case(polygons, 24, 10))
        # 不同根的深层子边接触；兄弟孔洞和 PAINT 接触。
        polygons = [rect(1,1,0,0,10.5,10), rect(2,2,10.5,0,24,10),
                    rect(3,3,1.5,1.5,10.5,8.5,1), rect(4,4,10.5,1.5,20.5,8.5,2),
                    rect(5,5,2.5,2.5,5.5,7.5,3,'HOLE'), rect(6,6,5.5,2.5,9.5,7.5,3),
                    rect(7,7,3.5,3.5,4.5,6.5,5)]
        rng.shuffle(polygons)
        cases.append(case(polygons,24,10))
    pixels=0
    for sample in cases:
        expected=[fraction_pixel(sample,x,y) for y in range(sample['image_height']) for x in range(sample['image_width'])]
        pixels+=len(expected)
        for candidate in (sample,reversed_case(sample)):
            for function in functions:
                if run_scan(function,candidate,pad=3,initialize=True) != expected:
                    raise AssertionError("Exact topology reference mismatch")
    print('special PASS',len(cases), 'cases',pixels,'reference pixels',len(cases)*6,'mask comparisons',flush=True)


