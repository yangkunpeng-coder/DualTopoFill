/*
 * validation.c — DualTopoFill 独立验证入口
 *
 * 只做几何验证，不写栅格。工作区布局与 dtf_rasterize 共用同一套切分逻辑，
 * 因此验证通过后，调用者可以用同一块内存继续走 dtf_rasterize_validated。
 */

#include "workspace_internal.h"

/*
 * 验证完整多边形集合。
 *
 * 前置：memory 容量不小于 dtf_workspace_size 的返回值。
 * 后置：不分配内存、不修改输入；失败时 error 描述首个检测到的违规几何关系。
 */
pf_status dtf_validate(
    const pf_polygon *polygons, size_t polygon_count, size_t width, size_t height,
    void *memory, size_t capacity, pf_error *error)
{
    dtf_workspace_layout layout;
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
    status = dtf_workspace_layout_init(&layout, memory, capacity, polygon_count, vertices, height);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    return pf_validate_geometry_layout(polygons, polygon_count, width, height, &layout.validation, error);
}
