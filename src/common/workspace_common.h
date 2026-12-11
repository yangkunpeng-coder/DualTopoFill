#ifndef PF_WORKSPACE_COMMON_H
#define PF_WORKSPACE_COMMON_H

#include "polygon_fill_types.h"
#include <stdbool.h>

typedef struct pf_memory_range
{
    const void *base;
    size_t bytes;
} pf_memory_range;

bool pf_ranges_overlap(pf_memory_range first, pf_memory_range second);

/* Inspect descriptor and point-array ranges without reading point coordinates. */
bool pf_input_overlaps(const pf_polygon *polygons, size_t polygon_count,
                       const pf_memory_range *ranges, size_t range_count);

/* 为一个数组预留自然对齐空间，并在容量不足或乘法溢出时安全失败。 */
bool pf_reserve_workspace_array(
    unsigned char *workspace_memory,
    size_t capacity_bytes,
    size_t *offset_bytes,
    size_t element_count,
    size_t element_size_bytes,
    size_t alignment,
    void **array_address);

/* 只汇总 point_count，不解引用 points；具体几何有效性由验证器检查。 */
pf_status pf_count_vertices(
    const pf_polygon *polygons,
    size_t polygon_count,
    size_t *total_vertex_count);

#endif
