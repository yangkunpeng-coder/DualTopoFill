#ifndef POLYGON_FILL_TYPES_H
#define POLYGON_FILL_TYPES_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Neutral data contract shared by the independent SPF and DTF APIs.
 * Algorithm-specific headers provide their own typedef aliases and entry points. */
#define PF_NO_PARENT UINT32_MAX
#define PF_NO_POLYGON_ID UINT32_MAX
#define PF_NO_POINT_INDEX ((size_t)-1)

typedef enum pf_operation
{
    PF_OPERATION_PAINT = 1,
    PF_OPERATION_HOLE = 2
} pf_operation;

typedef struct pf_point
{
    double x;
    double y;
} pf_point;

typedef struct pf_polygon
{
    uint32_t id;
    uint32_t parent_id;
    pf_operation operation;
    uint32_t class_id;
    const pf_point *points;
    size_t point_count;
} pf_polygon;

typedef struct pf_raster
{
    uint32_t *pixels;
    size_t width;
    size_t height;
    size_t stride_pixels;
    uint32_t background_value;
} pf_raster;

typedef enum pf_status
{
    PF_STATUS_OK = 0,
    PF_STATUS_INVALID_ARGUMENT = 1,
    PF_STATUS_INVALID_GEOMETRY = 2,
    PF_STATUS_INVALID_RASTER = 3,
    PF_STATUS_OUT_OF_MEMORY = 4,
    PF_STATUS_SIZE_OVERFLOW = 5,
    PF_STATUS_UNSUPPORTED_NUMERIC_FORMAT = 6,
    PF_STATUS_INSUFFICIENT_WORKSPACE = 7
} pf_status;

typedef enum pf_error_code
{
    PF_ERROR_NONE = 0,
    PF_ERROR_INVALID_ARGUMENT,
    PF_ERROR_DUPLICATE_POLYGON_ID,
    PF_ERROR_PARENT_NOT_FOUND,
    PF_ERROR_PARENT_CYCLE,
    PF_ERROR_ROOT_MUST_PAINT,
    PF_ERROR_OPERATION_NOT_ALTERNATING,
    PF_ERROR_TOO_FEW_POINTS,
    PF_ERROR_NULL_POINT_ARRAY,
    PF_ERROR_NONFINITE_COORDINATE,
    PF_ERROR_COORDINATE_OUT_OF_RANGE,
    PF_ERROR_DUPLICATE_CONSECUTIVE_POINT,
    PF_ERROR_ZERO_AREA,
    PF_ERROR_SELF_INTERSECTION,
    PF_ERROR_CHILD_NOT_STRICTLY_CONTAINED,
    PF_ERROR_UNDECLARED_NESTING,
    PF_ERROR_INTERIOR_OVERLAP,
    PF_ERROR_INVALID_RASTER,
    PF_ERROR_STRIDE_TOO_SMALL,
    PF_ERROR_SIZE_OVERFLOW,
    PF_ERROR_OUT_OF_MEMORY,
    PF_ERROR_NUMERIC_FORMAT_UNSUPPORTED,
    PF_ERROR_INVALID_OPERATION,
    PF_ERROR_INVALID_CLASS_ID,
    PF_ERROR_DUPLICATE_GEOMETRY,
    PF_ERROR_INVALID_POLYGON_ID,
    PF_ERROR_INSUFFICIENT_WORKSPACE
} pf_error_code;

typedef struct pf_error
{
    pf_error_code code;
    uint32_t polygon_id;
    uint32_t related_polygon_id;
    size_t point_index;
} pf_error;

#ifdef __cplusplus
}
#endif

#endif
