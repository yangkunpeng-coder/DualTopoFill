"""输入 ABI 与数据转换。"""
import ctypes as ct
from pathlib import Path

NONE = 2**32 - 1
FILES = {
    'data/correctness/fixed_cases.jsonl.gz': 72,
    'data/fuzz/valid_random_10000.jsonl.gz': 10000,
    'data/fuzz/invalid_random_2000.jsonl.gz': 2000,
    'data/stress/stress_90.jsonl.gz': 90,
}
ERRORS = ('NONE INVALID_ARGUMENT DUPLICATE_POLYGON_ID PARENT_NOT_FOUND '
          'PARENT_CYCLE ROOT_MUST_PAINT OPERATION_NOT_ALTERNATING TOO_FEW_POINTS '
          'NULL_POINT_ARRAY NONFINITE_COORDINATE COORDINATE_OUT_OF_RANGE '
          'DUPLICATE_CONSECUTIVE_POINT ZERO_AREA SELF_INTERSECTION '
          'CHILD_NOT_STRICTLY_CONTAINED UNDECLARED_NESTING INTERIOR_OVERLAP '
          'INVALID_RASTER STRIDE_TOO_SMALL SIZE_OVERFLOW OUT_OF_MEMORY '
          'NUMERIC_FORMAT_UNSUPPORTED INVALID_OPERATION INVALID_CLASS_ID '
          'DUPLICATE_GEOMETRY INVALID_POLYGON_ID INSUFFICIENT_WORKSPACE').split()

class Point(ct.Structure):
    _fields_ = [('x', ct.c_double), ('y', ct.c_double)]

class Polygon(ct.Structure):
    _fields_ = [('id', ct.c_uint32), ('parent_id', ct.c_uint32),
                ('operation', ct.c_int), ('class_id', ct.c_uint32),
                ('points', ct.POINTER(Point)), ('point_count', ct.c_size_t)]

class Error(ct.Structure):
    _fields_ = [('code', ct.c_int), ('polygon_id', ct.c_uint32),
                ('related_polygon_id', ct.c_uint32), ('point_index', ct.c_size_t)]

def bind(path):
    lib = ct.CDLL(str(Path(path).resolve()))
    fn = lib.algorithm_test_validate
    fn.argtypes = [ct.POINTER(Polygon), ct.c_size_t, ct.c_size_t,
                   ct.c_size_t, ct.POINTER(Error)]
    fn.restype = ct.c_int
    return fn

def uint32(value):
    if type(value) is not int or not 0 <= value <= NONE:
        raise ValueError(f'uint32 out of range: {value!r}')
    return value

def run_case(fn, case):
    geometry = case['polygons']
    polys = (Polygon * len(geometry))()
    keep = []
    for i, p in enumerate(geometry):
        points = (Point * len(p['points']))(*(Point(*xy) for xy in p['points']))
        keep.append(points)
        parent = NONE if p['parent_id'] is None else uint32(p['parent_id'])
        label = 0 if p['class_id'] is None else uint32(p['class_id'])
        op = {'PAINT': 1, 'HOLE': 2}.get(p['operation'], 0)
        polys[i] = Polygon(uint32(p['id']), parent, op, label, points, len(points))
    error = Error()
    status = fn(polys, len(polys), case['image_width'], case['image_height'], ct.byref(error))
    return status, error

