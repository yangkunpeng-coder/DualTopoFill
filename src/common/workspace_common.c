/*
 * workspace_common.c — 两种算法共用的工作区工具
 *
 * 提供三件事：内存区间重叠判定（pf_ranges_overlap / pf_input_overlaps）、
 * 顶点总数统计（pf_count_vertices），以及顺序分配器里的对齐预留
 * （pf_reserve_workspace_array）。这些函数不做任何算法决策，
 * 只负责让调用者在内核写入前确认"这几块内存互不重叠"。
 */

#include "workspace_common.h"

/*
 * 判定两个内存区间是否重叠。先比较起始地址再看跨度，
 * 这样即使地址回绕也不会误判；空区间一律视为不重叠。
 */
bool pf_ranges_overlap(pf_memory_range first, pf_memory_range second)
{
    if (first.base == NULL || second.base == NULL || first.bytes == 0 || second.bytes == 0)
    {
        return false;
    }
    const uintptr_t first_address = (uintptr_t)first.base;
    const uintptr_t second_address = (uintptr_t)second.base;
    return first_address <= second_address ? second_address - first_address < first.bytes
                                           : first_address - second_address < second.bytes;
}

/*
 * 判定所有多边形的顶点数组是否与给定区间集合重叠。
 * 用于在写入前拒绝"输入与输出/工作区别名"的调用。
 */
bool pf_input_overlaps(const pf_polygon *polygons, size_t polygon_count,
                       const pf_memory_range *ranges, size_t range_count)
{
    if (polygons == NULL || polygon_count > SIZE_MAX / sizeof(*polygons))
    {
        return false;
    }
    const pf_memory_range descriptors = {polygons, polygon_count * sizeof(*polygons)};
    for (size_t index = 0; index < range_count; ++index)
    {
        if (ranges[index].base == NULL || ranges[index].bytes == 0)
        {
            continue;
        }
        if (pf_ranges_overlap(descriptors, ranges[index]))
        {
            return true;
        }
        for (size_t i = 0; i < polygon_count; ++i)
        {
            if (polygons[i].point_count <= SIZE_MAX / sizeof(pf_point))
            {
                const pf_memory_range points = {polygons[i].points, polygons[i].point_count * sizeof(pf_point)};
                if (pf_ranges_overlap(points, ranges[index]))
                {
                    return true;
                }
            }
        }
    }
    return false;
}

/* 为一个数组预留自然对齐空间，并在容量不足或乘法溢出时安全失败。 */
bool pf_reserve_workspace_array(
    unsigned char *workspace_memory,
    size_t capacity_bytes,
    size_t *offset_bytes,
    size_t element_count,
    size_t element_size_bytes,
    size_t alignment,
    void **array_address)
{
    size_t padding_bytes;
    size_t array_size_bytes;

    *array_address = NULL;
    if (element_count == 0)
    {
        return true;
    }
    if (element_size_bytes == 0 || element_count > SIZE_MAX / element_size_bytes)
    {
        return false;
    }

    padding_bytes = (alignment - (*offset_bytes % alignment)) % alignment;
    if (*offset_bytes > SIZE_MAX - padding_bytes)
    {
        return false;
    }
    *offset_bytes += padding_bytes;
    array_size_bytes = element_count * element_size_bytes;
    if (*offset_bytes > SIZE_MAX - array_size_bytes)
    {
        return false;
    }
    if (workspace_memory != NULL)
    {
        if (*offset_bytes > capacity_bytes || array_size_bytes > capacity_bytes - *offset_bytes)
        {
            return false;
        }
        *array_address = workspace_memory + *offset_bytes;
    }
    *offset_bytes += array_size_bytes;
    return true;
}

/* 只汇总 point_count，不解引用 points；具体几何有效性由验证器检查。 */
pf_status pf_count_vertices(
    const pf_polygon *polygons,
    size_t polygon_count,
    size_t *total_vertex_count)
{
    size_t vertex_count_sum = 0;

    if (total_vertex_count == NULL || (polygon_count > 0 && polygons == NULL))
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    if (polygon_count > SIZE_MAX / sizeof(*polygons))
    {
        return PF_STATUS_SIZE_OVERFLOW;
    }
    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        if (polygons[polygon_index].point_count > SIZE_MAX - vertex_count_sum)
        {
            return PF_STATUS_SIZE_OVERFLOW;
        }
        vertex_count_sum += polygons[polygon_index].point_count;
    }
    *total_vertex_count = vertex_count_sum;
    return PF_STATUS_OK;
}
