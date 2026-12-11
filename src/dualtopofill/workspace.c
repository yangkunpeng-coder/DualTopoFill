#include "workspace_internal.h"

typedef union dtf_scan_alignment_types
{
    size_t index;
    pf_scan_edge edge;
    dtf_event event;
    dtf_edge_cache cache;
    pf_scan_state state;
} dtf_scan_alignment_types;

typedef union dtf_workspace_alignment_types
{
    pf_validation_alignment_types validation;
    dtf_scan_alignment_types scan;
} dtf_workspace_alignment_types;

pf_status dtf_scan_layout_init(
    dtf_scan_workspace *scan, void *workspace_memory, size_t capacity_bytes, size_t offset_bytes,
    size_t polygon_count, size_t total_vertex_count, size_t image_height, size_t *end)
{
    void *array_address;
    const pf_status reserve_failure = workspace_memory == NULL ? PF_STATUS_SIZE_OVERFLOW :
                                                                PF_STATUS_INSUFFICIENT_WORKSPACE;
    if (image_height == 0)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    if (total_vertex_count > SIZE_MAX / 8u || polygon_count > SIZE_MAX / 8u)
    {
        return PF_STATUS_SIZE_OVERFLOW;
    }
    const size_t event_capacity = total_vertex_count * 2u;
    const size_t row_count = dtf_dense_schedule(image_height, total_vertex_count) ? image_height : 0u;
    if (polygon_count > SIZE_MAX / sizeof(pf_scan_state) ||
        total_vertex_count > SIZE_MAX / sizeof(pf_scan_edge) ||
        total_vertex_count > SIZE_MAX / sizeof(dtf_edge_cache) ||
        event_capacity > SIZE_MAX / sizeof(dtf_event) || event_capacity > SIZE_MAX / sizeof(size_t) ||
        row_count > SIZE_MAX / sizeof(size_t))
    {
        return PF_STATUS_SIZE_OVERFLOW;
    }
    if (workspace_memory != NULL && (uintptr_t)workspace_memory % _Alignof(dtf_scan_alignment_types) != 0u)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }

    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, row_count, sizeof(size_t),
                   _Alignof(size_t), &array_address))
    {
        return reserve_failure;
    }
    scan->row_heads = array_address;

    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, total_vertex_count, sizeof(pf_scan_edge),
                   _Alignof(pf_scan_edge), &array_address))
    {
        return reserve_failure;
    }
    scan->edges = array_address;
    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, total_vertex_count,
                   sizeof(dtf_edge_cache), _Alignof(dtf_edge_cache), &array_address))
    {
        return reserve_failure;
    }
    scan->edge_cache = array_address;

    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, event_capacity, sizeof(dtf_event),
                   _Alignof(dtf_event), &array_address))
    {
        return reserve_failure;
    }
    scan->events = array_address;
    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, event_capacity,
                   sizeof(dtf_event), _Alignof(dtf_event), &array_address))
    {
        return reserve_failure;
    }
    scan->radix_events = array_address;
    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, event_capacity,
                   sizeof(size_t), _Alignof(size_t), &array_address))
    {
        return reserve_failure;
    }
    scan->radix_counts = array_address;

    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, polygon_count, sizeof(pf_scan_state),
                   _Alignof(pf_scan_state), &array_address))
    {
        return reserve_failure;
    }
    scan->states = array_address;
#if POLYGON_FILL_ENABLE_COST_STATS
    scan->stats = NULL;
#endif
    *end = offset_bytes;
    return PF_STATUS_OK;
}

pf_status dtf_workspace_layout_init(
    dtf_workspace_layout *layout, void *memory, size_t capacity, size_t polygon_count,
    size_t total_vertex_count, size_t image_height)
{
    size_t parent_end, validation_end, scan_end;
    if (layout == NULL || image_height == 0)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    pf_status status = pf_validation_layout_init(&layout->validation, memory, capacity,
        polygon_count, total_vertex_count, 0, &parent_end, &validation_end);
    if (status != PF_STATUS_OK)
    {
        return status;
    }
    status = dtf_scan_layout_init(&layout->scan, memory, capacity, parent_end,
                                  polygon_count, total_vertex_count, image_height, &scan_end);
    if (status != PF_STATUS_OK)
    {
        return status;
    }
    layout->scan.parent_indices = layout->validation.parents;
    layout->required_bytes = validation_end > scan_end ? validation_end : scan_end;
    return PF_STATUS_OK;
}

dtf_status dtf_workspace_size(
    size_t polygon_count, size_t total_vertex_count, size_t image_height,
    size_t *size_bytes, size_t *alignment)
{
    dtf_workspace_layout layout;
    if (size_bytes == NULL || alignment == NULL || size_bytes == alignment)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    const pf_status status = dtf_workspace_layout_init(&layout, NULL, 0,
        polygon_count, total_vertex_count, image_height);
    if (status == PF_STATUS_OK)
    {
        *size_bytes = layout.required_bytes;
        *alignment = _Alignof(dtf_workspace_alignment_types);
    }
    return status;
}

dtf_status dtf_scan_workspace_size(
    const pf_validated_geometry *validated, size_t *size_bytes, size_t *alignment)
{
    dtf_scan_workspace scan;
    size_t required;
    if (!pf_context_is_valid(validated) || size_bytes == NULL || alignment == NULL || size_bytes == alignment)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    const pf_status status = dtf_scan_layout_init(&scan, NULL, 0, 0,
        validated->polygon_count, validated->total_vertex_count, validated->height, &required);
    if (status == PF_STATUS_OK)
    {
        *size_bytes = required;
        *alignment = _Alignof(dtf_scan_alignment_types);
    }
    return status;
}
