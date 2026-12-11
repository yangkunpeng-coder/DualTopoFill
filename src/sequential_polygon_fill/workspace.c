/*
 * workspace.c — SequentialPolygonFill 工作区布局
 *
 * 与 dualtopofill/workspace.c 结构相同：按 P/E/H 依次切出行头、边、
 * 事件、排序缓冲和优先级数组；查询容量时传 NULL 内存复用同一套布局逻辑。
 */

#include "workspace_internal.h"

typedef union spf_scan_alignment_types
{
    size_t index;
    pf_scan_edge edge;
    pf_scan_event event;
    pf_scan_state state;
} spf_scan_alignment_types;

typedef union spf_workspace_alignment_types
{
    pf_validation_alignment_types validation;
    spf_scan_alignment_types scan;
} spf_workspace_alignment_types;

/*
 * 按 P/E/H 切分扫描区，从 prefix 偏移处开始。
 *
 * 数组顺序与 DualTopoFill 对称：行头 -> 边 -> 事件 -> 排序缓冲 -> 优先级树
 * -> 状态数组。H <= 2E 才分配稠密行头。
 */
pf_status spf_scan_layout_init(
    spf_scan_workspace *scan, void *workspace_memory, size_t capacity_bytes, size_t offset_bytes,
    size_t polygon_count, size_t total_vertex_count, size_t image_height, size_t *end)
{
    void *array_address;
    const pf_status reserve_failure = workspace_memory == NULL ? PF_STATUS_SIZE_OVERFLOW :
                                                                PF_STATUS_INSUFFICIENT_WORKSPACE;
    if (image_height == 0)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    if (total_vertex_count > SIZE_MAX / 3u || polygon_count > SIZE_MAX / 2u)
    {
        return PF_STATUS_SIZE_OVERFLOW;
    }
    const size_t event_capacity = total_vertex_count * 3u;
    const size_t tree_capacity = polygon_count * 2u;
    if (polygon_count > SIZE_MAX / sizeof(pf_scan_state) || tree_capacity > SIZE_MAX / sizeof(size_t) ||
        total_vertex_count > SIZE_MAX / sizeof(pf_scan_edge) ||
        event_capacity > SIZE_MAX / sizeof(pf_scan_event) || image_height > SIZE_MAX / sizeof(size_t))
    {
        return PF_STATUS_SIZE_OVERFLOW;
    }
    if (workspace_memory != NULL && (uintptr_t)workspace_memory % _Alignof(spf_scan_alignment_types) != 0u)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }

    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, image_height, sizeof(size_t),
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

    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, event_capacity, sizeof(pf_scan_event),
                   _Alignof(pf_scan_event), &array_address))
    {
        return reserve_failure;
    }
    scan->events = array_address;

    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, polygon_count, sizeof(pf_scan_state),
                   _Alignof(pf_scan_state), &array_address))
    {
        return reserve_failure;
    }
    scan->states = array_address;

    if (!pf_reserve_workspace_array(workspace_memory, capacity_bytes, &offset_bytes, tree_capacity, sizeof(size_t),
                   _Alignof(size_t), &array_address))
    {
        return reserve_failure;
    }
    scan->tree = array_address;
#if POLYGON_FILL_ENABLE_COST_STATS
    scan->stats = NULL;
#endif
    *end = offset_bytes;
    return PF_STATUS_OK;
}

/*
 * 切分"验证 + 扫描"共用的一块工作区；扫描区直接复用验证阶段的父索引。
 */
pf_status spf_workspace_layout_init(
    spf_workspace_layout *layout, void *memory, size_t capacity, size_t polygon_count,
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
    status = spf_scan_layout_init(&layout->scan, memory, capacity, parent_end,
                                  polygon_count, total_vertex_count, image_height, &scan_end);
    if (status != PF_STATUS_OK)
    {
        return status;
    }
    layout->scan.parent_indices = layout->validation.parents;
    layout->required_bytes = validation_end > scan_end ? validation_end : scan_end;
    return PF_STATUS_OK;
}

/* 查询完整流程所需工作区，只依赖 P/E/H，不分配内存。 */
pf_status spf_workspace_size(
    size_t polygon_count, size_t total_vertex_count, size_t image_height,
    size_t *size_bytes, size_t *alignment)
{
    spf_workspace_layout layout;
    if (size_bytes == NULL || alignment == NULL || size_bytes == alignment)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    const pf_status status = spf_workspace_layout_init(&layout, NULL, 0,
        polygon_count, total_vertex_count, image_height);
    if (status == PF_STATUS_OK)
    {
        *size_bytes = layout.required_bytes;
        *alignment = _Alignof(spf_workspace_alignment_types);
    }
    return status;
}

/* 查询已验证上下文的独立扫描区容量。 */
pf_status spf_scan_workspace_size(
    const pf_validated_geometry *validated, size_t *size_bytes, size_t *alignment)
{
    spf_scan_workspace scan;
    size_t required;
    if (!pf_context_is_valid(validated) || size_bytes == NULL || alignment == NULL || size_bytes == alignment)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    const pf_status status = spf_scan_layout_init(&scan, NULL, 0, 0,
        validated->polygon_count, validated->total_vertex_count, validated->height, &required);
    if (status == PF_STATUS_OK)
    {
        *size_bytes = required;
        *alignment = _Alignof(spf_scan_alignment_types);
    }
    return status;
}
