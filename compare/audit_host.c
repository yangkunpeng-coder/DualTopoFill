/* 测试宿主负责分配、输入适配与审计；生产计算入口不申请内存。 */
#include "benchmark_adapter.h"


#include <stdlib.h>

#if POLYGON_FILL_ENABLE_WRITE_AUDIT
#include "instrumented_scan.h"
#endif

static int scan_with_audit(
    const pf_polygon *polygons, size_t polygon_count, pf_raster *raster,
    benchmark_workspace_layout *layout, size_t *audit)
{
    pf_span_writer writer;
    audit[0] = audit[1] = audit[2] = 0;
#if POLYGON_FILL_ENABLE_WRITE_AUDIT
    const size_t pixel_count = raster->width * raster->height;
    unsigned char *counts = malloc(pixel_count);
    if (counts == NULL || !pf_write_audit_init(&writer, raster, counts, pixel_count))
    {
        free(counts);
        return -2;
    }
    writer.require_order = true;
#else
    writer.raster = raster;
#endif

    benchmark_scan_execute(polygons, polygon_count, &writer, &layout->scan);
#if POLYGON_FILL_ENABLE_WRITE_AUDIT
    const pf_write_audit_result result = pf_write_audit_finish(&writer);
    audit[0] = result.missing_pixels;
    audit[1] = result.duplicate_pixels;
    audit[2] = (size_t)result.invalid_span;
    free(counts);
#endif
    return audit[0] != 0 || audit[1] != 0 || audit[2] != 0 ? -3 : 0;
}

#if POLYGON_FILL_ENABLE_WRITE_AUDIT
int algorithm_test_scan_validated(
    const pf_validated_geometry *validated, pf_raster *raster, size_t *audit)
{
    benchmark_workspace_layout layout;
    void *memory = NULL;
    const pf_status status = instrumented_scan_layout(validated, raster, &layout, &memory);
    int result = (int)status;
    if (status == PF_STATUS_OK)
    {
        result = scan_with_audit(validated->polygons, validated->polygon_count, raster, &layout, audit);
    }
    free(memory);
    return result;
}
#endif

static pf_status validate_with_host_workspace(
    const pf_polygon *polygons,
    size_t polygon_count,
    size_t width,
    size_t height,
    pf_error *error)
{
    size_t total_vertex_count = 0;
    size_t workspace_size = 0;
    size_t workspace_alignment = 0;
    void *workspace_memory;

    if (polygon_count > 0 && polygons == NULL)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        if (polygons[polygon_index].point_count > SIZE_MAX - total_vertex_count)
        {
            return PF_STATUS_SIZE_OVERFLOW;
        }
        total_vertex_count += polygons[polygon_index].point_count;
    }

    pf_status status = benchmark_workspace_size(polygon_count, total_vertex_count, height,
                                                &workspace_size, &workspace_alignment);
    if (status != PF_STATUS_OK)
    {
        return status;
    }
    (void)workspace_alignment;
    workspace_memory = malloc(workspace_size);
    if (workspace_memory == NULL)
    {
        return PF_STATUS_OUT_OF_MEMORY;
    }

    status = benchmark_public_validate(polygons, polygon_count, width, height,
                                       workspace_memory, workspace_size, error);
    free(workspace_memory);
    return status;
}

/* 几何测试宿主：仅在宿主层分配工作空间，公共验证器本身不分配。 */
int algorithm_test_validate(
    const pf_polygon *polygons,
    size_t polygon_count,
    size_t width,
    size_t height,
    pf_error *error)
{
    return (int)validate_with_host_workspace(polygons, polygon_count, width, height, error);
}

/* 仅供 ctypes 回归测试；audit 为漏写、重复写入、非法区间计数。 */
int algorithm_test_scan(
    const pf_polygon *polygons,
    size_t polygon_count,
    pf_raster *raster,
    pf_error *error,
    size_t *audit)
{
    size_t total_vertex_count = 0;
    size_t workspace_size = 0;
    size_t workspace_alignment = 0;
    benchmark_workspace_layout layout;

    if (raster == NULL || raster->pixels == NULL || audit == NULL ||
        raster->width == 0 || raster->height == 0 ||
        raster->stride_pixels < raster->width || raster->background_value != 0)
    {
        return -1;
    }
    if (raster->height > SIZE_MAX / raster->width ||
        raster->height - 1u > (SIZE_MAX - raster->width) / raster->stride_pixels ||
        (raster->height - 1u) * raster->stride_pixels + raster->width > SIZE_MAX / sizeof(uint32_t))
    {
        return -1;
    }
    audit[0] = 0;
    audit[1] = 0;
    audit[2] = 0;
    pf_status status = pf_count_vertices(polygons, polygon_count, &total_vertex_count);
    if (status != PF_STATUS_OK)
    {
        return (int)status;
    }
    status = benchmark_workspace_size(polygon_count, total_vertex_count, raster->height,
                                &workspace_size, &workspace_alignment);
    if (status != PF_STATUS_OK)
    {
        return (int)status;
    }
    void *workspace_memory = malloc(workspace_size);
    if (workspace_memory == NULL)
    {
        return -2;
    }
    status = benchmark_workspace_layout_init(&layout, workspace_memory, workspace_size,
                                       polygon_count, total_vertex_count, raster->height);
    if (status == PF_STATUS_OK)
    {
        status = benchmark_validate_internal(polygons, polygon_count, raster->width, raster->height,
                                       &layout.validation, error);
    }
    if (status != PF_STATUS_OK)
    {
        free(workspace_memory);
        return (int)status;
    }

    const int result = scan_with_audit(polygons, polygon_count, raster, &layout, audit);
    free(workspace_memory);
    return result;
}

#if POLYGON_FILL_ENABLE_WRITE_AUDIT == 0
/* 测试正式公开入口；分配发生在宿主适配层，不在 benchmark_public_rasterize 内部。 */
int algorithm_test_public_rasterize(
    const pf_polygon *polygons,
    size_t polygon_count,
    pf_raster *raster,
    pf_error *error,
    size_t *audit)
{
    size_t total_vertex_count = 0;
    size_t workspace_size = 0;
    size_t workspace_alignment = 0;
    void *workspace_memory;

    if (raster == NULL || audit == NULL || (polygon_count > 0 && polygons == NULL))
    {
        return (int)PF_STATUS_INVALID_ARGUMENT;
    }
    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        if (polygons[polygon_index].point_count > SIZE_MAX - total_vertex_count)
        {
            return (int)PF_STATUS_SIZE_OVERFLOW;
        }
        total_vertex_count += polygons[polygon_index].point_count;
    }

    pf_status status = benchmark_workspace_size(polygon_count, total_vertex_count, raster->height,
                                           &workspace_size, &workspace_alignment);
    if (status != PF_STATUS_OK)
    {
        return (int)status;
    }
    (void)workspace_alignment;
    workspace_memory = malloc(workspace_size);
    if (workspace_memory == NULL)
    {
        return (int)PF_STATUS_OUT_OF_MEMORY;
    }

    audit[0] = 0;
    audit[1] = 0;
    audit[2] = 0;
    status = benchmark_public_rasterize(polygons, polygon_count, raster,
                           workspace_memory, workspace_size, error);
    free(workspace_memory);
    return (int)status;
}
#endif
