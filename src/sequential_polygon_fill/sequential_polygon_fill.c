/*
 * sequential_polygon_fill.c — SequentialPolygonFill 内核
 *
 * 原始基线算法：逐行收集活动边，按覆盖优先级排序后顺序写入像素标签，
 * 后写的标签覆盖先写的。它是 DualTopoFill 的对照组，语义上不保证
 * 每个逻辑像素只写一次，因此性能对比只在公共已验证接口区间内进行。
 */

#include "sequential_polygon_fill.h"
#include "scan_primitives.h"

#include <math.h>

/* 事件按列比较，相等时保持插入顺序，保证同一行内顺序稳定。 */
static bool event_less(pf_scan_event left_event, pf_scan_event right_event, spf_scan_workspace *workspace)
{
    PF_COST_ADD(workspace, sort_comparisons, 1);
    if (left_event.column != right_event.column)
    {
        return left_event.column < right_event.column;
    }
    return left_event.polygon_index < right_event.polygon_index;
}

/* 原地堆排序，无递归、无隐式堆内存分配。相同 (x,polygon) 的顺序不影响结果。 */
/* 事件堆的下沉操作；排序键为列号，相等时保持插入顺序。 */
static void sift_down(pf_scan_event *events, size_t root, size_t count, spf_scan_workspace *workspace)
{
    while (root < count / 2)
    {
        size_t child = root * 2 + 1;
        if (child + 1 < count && event_less(events[child], events[child + 1], workspace))
        {
            ++child;
        }
        if (!event_less(events[root], events[child], workspace))
        {
            break;
        }
        const pf_scan_event swap = events[root];
        events[root] = events[child];
        events[child] = swap;
        root = child;
    }
}

/* 事件堆排序：先建堆再逐个取出，得到按列稳定的顺序。 */
static void sort_events(pf_scan_event *events, size_t count, spf_scan_workspace *workspace)
{
    // 短事件表采用有固定上界的插入排序；长表仍采用 O(K log K) 堆排序。
    if (count <= 12)
    {
        for (size_t event_index = 1; event_index < count; ++event_index)
        {
            const pf_scan_event event = events[event_index];
            size_t slot = event_index;
            while (slot > 0 && event_less(event, events[slot - 1], workspace))
            {
                events[slot] = events[slot - 1];
                --slot;
            }
            events[slot] = event;
        }
        return;
    }
    for (size_t remaining = count / 2; remaining > 0; --remaining)
    {
        sift_down(events, remaining - 1, count, workspace);
    }
    for (size_t remaining = count; remaining > 1; --remaining)
    {
        const pf_scan_event swap = events[0];
        events[0] = events[remaining - 1];
        events[remaining - 1] = swap;
        sift_down(events, 0, remaining - 1, workspace);
    }
}

/* 计数构建记录逻辑写入数量；非计数构建不记录计数器。 */
static void write_span(spf_scan_workspace *workspace, pf_span_writer *writer, size_t row_index,
                       size_t begin_x, size_t end_x, uint32_t label)
{
    if (begin_x != end_x)
    {
        PF_COST_ADD(workspace, spans, 1);
        PF_COST_ADD(workspace, pixel_writes, end_x - begin_x);
        pf_write_span(writer, row_index, begin_x, end_x, label);
    }
}

/*
 * 取本行活动边并生成事件：边链表按行推进，只有与新采样行相交的边才产生事件。
 */
static size_t collect_events(spf_scan_workspace *workspace, size_t *active_head, size_t row_index, size_t width)
{
    size_t edge_index = workspace->row_heads[row_index];
    while (edge_index != PF_NO_INDEX)
    {
        const size_t next_edge = workspace->edges[edge_index].next;
        workspace->edges[edge_index].next = *active_head;
        *active_head = edge_index;
        edge_index = next_edge;
    }
    size_t event_count = 0;
#if POLYGON_FILL_ENABLE_COST_STATS
    uint64_t row_active_count = 0;
#endif
    size_t *link = active_head;
    const double sample_y = (double)row_index + 0.5;
    while (*link != PF_NO_INDEX)
    {
        pf_scan_edge *edge = &workspace->edges[*link];
        if (edge->end_row <= row_index)
        {
            *link = edge->next;
        }
        else
        {
#if POLYGON_FILL_ENABLE_COST_STATS
            ++row_active_count;
#endif
            event_count = pf_append_edge_events(edge, sample_y, width, workspace->events, event_count, PF_SCAN_STATS(workspace));
            link = &edge->next;
        }
    }
    PF_COST_ADD(workspace, active_edges, row_active_count);
    PF_COST_MAX(workspace, peak_active_edges, row_active_count);
    PF_COST_ADD(workspace, events, event_count);
    PF_COST_ADD(workspace, scan_rows, 1);
    return event_count;
}
/* SPF 对照：低优先级先覆盖，高优先级最后覆盖。使用与 DTF 相同的精确整数键和事件规则。
 * 整张背景先清零；各环独立扫描其 Y 包围范围，只覆盖本环的闭区域。 */
static bool priority_less(const pf_polygon *polygons, spf_scan_workspace *workspace,
                          size_t first_index, size_t second_index)
{
    PF_COST_ADD(workspace, sort_comparisons, 1);
    return pf_choose_winner(polygons, workspace->states, first_index, second_index) == second_index;
}

/* 优先级堆下沉：比较键为覆盖优先级，堆顶是最先写入的环。 */
static void sift_priority(const pf_polygon *polygons, spf_scan_workspace *workspace,
                          size_t root_index, size_t count)
{
    size_t *order = workspace->tree;
    while (root_index < count / 2)
    {
        size_t child_index = root_index * 2 + 1;
        if (child_index + 1 < count && priority_less(polygons, workspace, order[child_index], order[child_index + 1]))
        {
            ++child_index;
        }
        if (!priority_less(polygons, workspace, order[root_index], order[child_index]))
        {
            break;
        }
        const size_t swap = order[root_index];
        order[root_index] = order[child_index];
        order[child_index] = swap;
        root_index = child_index;
    }
}

/*
 * 按覆盖优先级对多边形排序：低优先级先写、高优先级后写，
 * 后写者的标签覆盖先写者，这正是基线算法的语义。
 */
static void sort_priority(const pf_polygon *polygons, size_t polygon_count, spf_scan_workspace *workspace)
{
    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        workspace->tree[polygon_index] = polygon_index;
    }
    for (size_t remaining = polygon_count / 2; remaining > 0; --remaining)
    {
        sift_priority(polygons, workspace, remaining - 1, polygon_count);
    }
    for (size_t remaining = polygon_count; remaining > 1; --remaining)
    {
        const size_t swap = workspace->tree[0];
        workspace->tree[0] = workspace->tree[remaining - 1];
        workspace->tree[remaining - 1] = swap;
        sift_priority(polygons, workspace, 0, remaining - 1);
    }
}

/*
 * 解析一行：排序事件、按奇偶确定覆盖区间，再按优先级顺序把标签写入，
 * 后写的覆盖先写的。
 */
static void resolve_spf_row(spf_scan_workspace *workspace, pf_span_writer *writer,
                            size_t row_index, size_t event_count, uint32_t label)
{
    sort_events(workspace->events, event_count, workspace);
    bool parity = false;
    size_t boundary_count = 0;
    size_t previous_x = 0;
    size_t event_index = 0;
    while (event_index < event_count)
    {
        const size_t next_x = workspace->events[event_index].column;
        const bool was_candidate = parity || boundary_count != 0;
        PF_COST_ADD(workspace, event_groups, 1);
        do
        {
            switch (workspace->events[event_index].kind)
            {
                case PF_EVENT_TOGGLE:
                    parity = !parity;
                    break;
                case PF_EVENT_BOUNDARY_BEGIN:
                    ++boundary_count;
                    break;
                case PF_EVENT_BOUNDARY_END:
                    --boundary_count;
                    break;
            }
            ++event_index;
        }
        while (event_index < event_count && workspace->events[event_index].column == next_x);
        const bool is_candidate = parity || boundary_count != 0;
        if (was_candidate != is_candidate)
        {
            if (was_candidate)
            {
                write_span(workspace, writer, row_index, previous_x, next_x, label);
            }
            previous_x = next_x;
        }
    }
}

/*
 * 顺序填充主循环：整张背景先清零，再逐行收集事件、按优先级写标签。
 */
void sequential_polygon_fill_execute(const pf_polygon *polygons, size_t polygon_count,
                     pf_span_writer *writer, spf_scan_workspace *workspace)
{
    const size_t height = writer->raster->height;
    const size_t width = writer->raster->width;
    pf_prepare_depths(polygon_count, workspace->parent_indices, workspace->states, PF_SCAN_STATS(workspace));
    sort_priority(polygons, polygon_count, workspace);
    for (size_t row_index = 0; row_index < height; ++row_index)
    {
        write_span(workspace, writer, row_index, 0, width, 0);
        PF_COST_ADD(workspace, clear_writes, width);
    }
    for (size_t order_index = 0; order_index < polygon_count; ++order_index)
    {
        const size_t polygon_index = workspace->tree[order_index];
        const pf_polygon *polygon = &polygons[polygon_index];
        double min_y = polygon->points[0].y;
        double max_y = min_y;
        for (size_t point_index = 1; point_index < polygon->point_count; ++point_index)
        {
            min_y = fmin(min_y, polygon->points[point_index].y);
            max_y = fmax(max_y, polygon->points[point_index].y);
        }
        const size_t first_row = pf_center_bound(min_y, false);
        const size_t past_last_row = pf_center_bound(max_y, true);
        if (first_row >= past_last_row)
        {
            continue;
        }
        for (size_t row_index = first_row; row_index < past_last_row; ++row_index)
        {
            workspace->row_heads[row_index] = PF_NO_INDEX;
        }
        (void)pf_prepare_polygon_edges(polygon, polygon_index, 0, workspace->edges, workspace->row_heads, PF_SCAN_STATS(workspace));
        size_t active_head = PF_NO_INDEX;
        const uint32_t label = polygon->operation == PF_OPERATION_HOLE ? 0 : polygon->class_id;
        for (size_t row_index = first_row; row_index < past_last_row; ++row_index)
        {
            const size_t event_count = collect_events(workspace, &active_head, row_index, width);
            resolve_spf_row(workspace, writer, row_index, event_count, label);
        }
    }
}
