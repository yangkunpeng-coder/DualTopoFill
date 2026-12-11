/*
 * dualtopofill.c — DualTopoFill 公共栅格化入口
 *
 * 把公共 API 的调用序列串起来：检查输出栅格、统计顶点、切分工作区、
 * 共享几何验证，最后进入全局扫描。本文件只做编排，扫描实现在
 * dualtopofill_scan.c。
 *
 * 关键契约：
 * - 任何失败都不修改输出缓冲区；验证失败时扫描尚未开始。
 * - 公共入口要求未插桩构建，写审计版本只用于评测宿主。
 */

#include "workspace_internal.h"
#include "raster_contract.h"

#if POLYGON_FILL_ENABLE_WRITE_AUDIT != 0
#error The public rasterization entry point requires an uninstrumented scan.
#endif

/*
 * 公共入口：几何验证与扫描一次完成。
 *
 * 流程：检查 raster 描述符 -> 统计顶点总数 E -> 按 P/E/H 切分工作区
 * -> 前半段做共享几何验证 -> 后半段执行全局扫描。
 *
 * 前置：memory 容量不小于 dtf_workspace_size 的返回值。
 * 后置：成功时每个逻辑像素恰好写入一次，行尾 padding 保持不变；
 *       失败时输出保持调用前的状态。
 */
pf_status dtf_rasterize(
    const pf_polygon *polygons, size_t polygon_count, pf_raster *raster,
    void *memory, size_t capacity, pf_error *error)
{
    dtf_workspace_layout layout;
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
    status = dtf_workspace_layout_init(&layout, memory, capacity, polygon_count, vertices, raster->height);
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
    dtf_scan_execute(polygons, polygon_count, &writer, &layout.scan);
    return PF_STATUS_OK;
}

/*
 * 已验证入口：跳过几何验证，直接用上下文里的父索引执行扫描。
 *
 * 前置：validated 来自 pf_validate_geometry，栅格宽高与其一致；
 * 工作区只需容纳扫描数组，required 为 0 时允许 memory 为 NULL。
 * 后置：成功时输出与 dtf_rasterize 逐字节一致；失败时输出不变。
 */
pf_status dtf_rasterize_validated(
    const pf_validated_geometry *validated, pf_raster *raster,
    void *memory, size_t capacity, pf_error *error)
{
    dtf_scan_workspace scan;
    size_t required;
    pf_status status = pf_check_validated_raster(validated, raster, memory, capacity, error);
    if (status != PF_STATUS_OK)
    {
        return status;
    }
    status = dtf_scan_layout_init(&scan, memory, capacity, 0, validated->polygon_count,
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
    dtf_scan_execute(validated->polygons, validated->polygon_count, &writer, &scan);
    return pf_api_status(PF_STATUS_OK, error);
}
