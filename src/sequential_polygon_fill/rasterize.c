/*
 * rasterize.c — SequentialPolygonFill 公共栅格化入口
 *
 * 与 dualtopofill.c 一一对应：检查栅格、统计顶点、切分工作区、
 * 共享几何验证，最后调用顺序填充内核。两个算法共用同一套验证与工作区
 * 布局，保证对比实验里只有栅格化内核不同。
 */

#include "workspace_internal.h"
#include "raster_contract.h"

#if POLYGON_FILL_ENABLE_WRITE_AUDIT != 0
#error The public rasterization entry point requires an uninstrumented scan.
#endif

/*
 * 公共入口：几何验证与顺序填充一次完成。
 *
 * 前置：memory 容量不小于工作区查询的返回值。
 * 后置：成功时按覆盖优先级写出全部逻辑像素；失败时输出保持原样。
 */
pf_status spf_rasterize(
    const pf_polygon *polygons, size_t polygon_count, pf_raster *raster,
    void *memory, size_t capacity, pf_error *error)
{
    spf_workspace_layout layout;
    size_t ignored_bytes, vertices;
    pf_status status = pf_check_raster(raster, &ignored_bytes);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    status = pf_count_vertices(polygons, polygon_count, &vertices);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    if (memory == NULL)
    {
        return pf_api_status(PF_STATUS_INSUFFICIENT_WORKSPACE, error);
    }
    status = spf_workspace_layout_init(&layout, memory, capacity, polygon_count, vertices, raster->height);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    status = pf_validate_geometry_layout(polygons, polygon_count, raster->width, raster->height,
                                         &layout.validation, error);
    if (status != PF_STATUS_OK)
    {
        return status;
    }

    pf_span_writer writer = {.raster = raster};
    sequential_polygon_fill_execute(polygons, polygon_count, &writer, &layout.scan);
    return PF_STATUS_OK;
}

/*
 * 已验证入口：跳过几何验证，直接复用上下文里的父索引执行填充。
 * 工作区只需容纳扫描数组，required 为 0 时允许 memory 为 NULL。
 */
pf_status spf_rasterize_validated(
    const pf_validated_geometry *validated, pf_raster *raster,
    void *memory, size_t capacity, pf_error *error)
{
    spf_scan_workspace scan;
    size_t required;
    pf_status status = pf_check_validated_raster(validated, raster, memory, capacity, error);
    if (status != PF_STATUS_OK)
    {
        return status;
    }
    status = spf_scan_layout_init(&scan, memory, capacity, 0, validated->polygon_count,
                                  validated->total_vertex_count, validated->height, &required);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    if (memory == NULL && required != 0)
    {
        return pf_api_status(PF_STATUS_INSUFFICIENT_WORKSPACE, error);
    }

    scan.parent_indices = validated->parents;
    pf_span_writer writer = {.raster = raster};
    sequential_polygon_fill_execute(validated->polygons, validated->polygon_count, &writer, &scan);
    return pf_api_status(PF_STATUS_OK, error);
}

/*
 * 只做几何验证，不写栅格；与 dtf_validate 使用同一套验证实现。
 */
pf_status spf_validate(
    const pf_polygon *polygons, size_t polygon_count, size_t width, size_t height,
    void *memory, size_t capacity, pf_error *error)
{
    spf_workspace_layout layout;
    size_t vertices;
    pf_status status = pf_count_vertices(polygons, polygon_count, &vertices);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    if (memory == NULL)
    {
        return pf_api_status(PF_STATUS_INSUFFICIENT_WORKSPACE, error);
    }
    status = spf_workspace_layout_init(&layout, memory, capacity, polygon_count, vertices, height);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    return pf_validate_geometry_layout(polygons, polygon_count, width, height, &layout.validation, error);
}
