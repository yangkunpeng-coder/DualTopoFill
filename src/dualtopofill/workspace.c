/*
 * workspace.c — DualTopoFill 工作区布局
 *
 * 工作区是一个顺序分配器：调用者给一块连续内存，这里按固定顺序切出
 * 父索引、边、边缓存、事件、基数排序缓冲和深度状态数组，只返回总字节数
 * 与起始对齐值。查询容量时传入 NULL 内存，走的是同一套布局逻辑，
 * 因此"查询值"与"实际切分"不会出现两套不一致的算法。
 *
 * 对齐：两个 union 把所有会放进工作区的类型列在一起，用它们求最大对齐；
 * 因此工作区必须是"无声明类型"的存储（如 malloc 返回值），
 * 给 unsigned char 数组加 alignas 不满足 ISO C17 有效类型规则。
 */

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

/*
 * 按 P/E/H 切分扫描区，从 offset_bytes 处开始。
 *
 * 数组顺序：row_heads(H 或 0) -> edges(E) -> edge_cache(E) -> events(2E)
 * -> radix_events(2E) -> radix_counts(2E) -> states(P)。
 * H <= 2E 时才分配稠密行头，否则扫描改用边链表调度，row_count 取 0。
 *
 * @param end 输出本次切分结束处的偏移，供上层计算总需求。
 * @return 内存不足、尺寸溢出或起始地址未对齐时返回对应状态。
 */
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

/*
 * 切分"验证 + 扫描"共用的一块工作区。
 *
 * 验证区先放父索引，扫描区紧随其后，并直接复用验证阶段写好的 parents，
 * 因此验证通过后无需再复制父索引即可进入扫描。
 * required_bytes 取两段末端的较大值。
 */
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

/*
 * 查询完整流程所需工作区。只读取 P/E/H，不碰顶点数据，也不分配内存；
 * 两个输出参数不得重叠。
 */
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

/*
 * 查询已验证上下文的独立扫描区容量。
 * 只依赖上下文里的 P/E/H，不需要顶点数据；所需容量为 0 时允许空工作区。
 */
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
