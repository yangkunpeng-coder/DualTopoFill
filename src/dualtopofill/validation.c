#include "workspace_internal.h"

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
