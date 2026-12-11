#include "workspace_internal.h"
#include "raster_contract.h"

#if POLYGON_FILL_ENABLE_WRITE_AUDIT != 0
#error The public rasterization entry point requires an uninstrumented scan.
#endif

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
