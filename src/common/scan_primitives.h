#ifndef PF_SCAN_PRIMITIVES_H
#define PF_SCAN_PRIMITIVES_H

#include "scan_types.h"
#include "geometry_predicates.h"
#include <math.h>

/* 返回首个中心 >= coordinate 的索引；strict_upper 为真时改用严格大于。
 * 分离整数和小数部分，避免直接 coordinate-0.5 在临界坐标上的舍入。 */
static inline size_t pf_center_bound(double coordinate, bool strict_upper)
{
    const double integer_part = floor(coordinate);
    const double fractional_part = coordinate - integer_part;
    const bool advance = strict_upper ? fractional_part >= 0.5 : fractional_part > 0.5;
    return (size_t)integer_part + (size_t)advance;
}

/* 只构建与至少一个像素采样行相交的边；横边与上端点保留闭边界语义。 */
static inline size_t pf_prepare_polygon_edges(const pf_polygon *polygon, size_t polygon_index,
                                    size_t edge_count, pf_scan_edge *edges,
                                    size_t *row_heads, pf_cost_stats *stats)
{
    for (size_t edge_index = 0; edge_index < polygon->point_count; ++edge_index)
    {
        pf_point lower_point = polygon->points[edge_index];
        pf_point upper_point = polygon->points[(edge_index + 1) % polygon->point_count];
        if (lower_point.y > upper_point.y)
        {
            const pf_point swap = lower_point;
            lower_point = upper_point;
            upper_point = swap;
        }
        const size_t first_row = pf_center_bound(lower_point.y, false);
        const size_t past_last_row = pf_center_bound(upper_point.y, true);
        if (first_row >= past_last_row)
        {
            continue;
        }
        edges[edge_count] = (pf_scan_edge){lower_point, upper_point, polygon_index,
                                                      past_last_row, row_heads ? row_heads[first_row] : first_row};
        if (row_heads) row_heads[first_row] = edge_count;
        ++edge_count;
        PF_STATS_ADD(stats, edges_built, 1);
    }
    return edge_count;
}

/* 判断采样中心位于边的左侧还是右侧，返回值即方向判定的符号。 */
static inline int pf_compare_center(const pf_scan_edge *edge, size_t column, double sample_y, pf_cost_stats *stats)
{
    const pf_point sample = {(double)column + 0.5, sample_y};
    // 边已按 Y 增序：行列式正值表示像素中心严格位于交点左侧。
    PF_STATS_ADD(stats, crossing_predicates, 1);
#if POLYGON_FILL_ENABLE_COST_STATS
    return pf_orientation_counted(edge->lower_point, edge->upper_point, sample, stats);
#else
    return pf_orientation(edge->lower_point, edge->upper_point, sample);
#endif
}

/*
 * 计算交点所在列，并在 *on_center 标记采样点是否精确落在整数中心上。
 * 垂直边走捷径，其余用精确谓词求交点列。
 */
static inline size_t pf_crossing_key(const pf_scan_edge *edge, size_t width, double sample_y, bool *on_center, pf_cost_stats *stats)
{
    // 垂直边交点恒为端点 X；两个精确中心界相差 1 当且仅当中心命中。
    if (edge->lower_point.x == edge->upper_point.x)
    {
        const size_t event_x = pf_center_bound(edge->lower_point.x, false);
        *on_center = pf_center_bound(edge->lower_point.x, true) != event_x;
        PF_STATS_ADD(stats, vertical_shortcuts, 1);
        return event_x;
    }
    PF_STATS_ADD(stats, crossing_searches, 1);
    const double fraction = (sample_y - edge->lower_point.y) / (edge->upper_point.y - edge->lower_point.y);
    double estimate = edge->lower_point.x + fraction * (edge->upper_point.x - edge->lower_point.x);
    if (estimate < 0.0)
    {
        estimate = 0.0;
    }
    else if (estimate > (double)width)
    {
        estimate = (double)width;
    }
    size_t event_x = pf_center_bound(estimate, false);
    // 浮点交点仅作猜测。相邻中心的精确符号判定才是整数键的依据。
    const bool left_bound_valid = event_x == 0 || pf_compare_center(edge, event_x - 1, sample_y, stats) > 0;
    int right_side = event_x == width ? -1 : pf_compare_center(edge, event_x, sample_y, stats);
    if (!left_bound_valid || right_side > 0)
    {
        PF_STATS_ADD(stats, crossing_fallbacks, 1);
        size_t lower = 0;
        size_t upper = width;
        while (lower < upper)
        {
            const size_t middle = lower + (upper - lower) / 2;
            if (pf_compare_center(edge, middle, sample_y, stats) > 0)
            {
                lower = middle + 1;
            }
            else
            {
                upper = middle;
            }
        }
        event_x = lower;
        right_side = event_x == width ? -1 : pf_compare_center(edge, event_x, sample_y, stats);
    }
    *on_center = event_x < width && right_side == 0;
    return event_x;
}

/* 追加一个"闭边界"事件对：begin_x 进入、end_x 退出，返回新的事件数。 */
static inline size_t pf_append_boundary(pf_scan_event *events, size_t event_count, size_t polygon_index, size_t begin_x, size_t end_x)
{
    if (begin_x < end_x)
    {
        events[event_count] = (pf_scan_event){begin_x, polygon_index, PF_EVENT_BOUNDARY_BEGIN};
        events[event_count + 1] = (pf_scan_event){end_x, polygon_index, PF_EVENT_BOUNDARY_END};
        event_count += 2;
    }
    return event_count;
}

/*
 * 由一条边生成本行的扫描事件。
 *
 * 水平边只产生两个端点事件；非水平边先判断采样点是否为精确中心命中，
 * 再按上下端点决定翻转标志。整数快路径不可用时回退到公共精确谓词。
 */
static inline size_t pf_append_edge_events(const pf_scan_edge *edge, double sample_y, size_t width,
                                 pf_scan_event *events, size_t event_count, pf_cost_stats *stats)
{
    if (edge->lower_point.y == edge->upper_point.y)
    {
        const double min_x = fmin(edge->lower_point.x, edge->upper_point.x);
        const double max_x = fmax(edge->lower_point.x, edge->upper_point.x);
        return pf_append_boundary(events, event_count, edge->polygon_index,
                               pf_center_bound(min_x, false), pf_center_bound(max_x, true));
    }
    if (sample_y == edge->upper_point.y)
    {
        return pf_append_boundary(events, event_count, edge->polygon_index,
                               pf_center_bound(edge->upper_point.x, false), pf_center_bound(edge->upper_point.x, true));
    }
    bool on_center;
    const size_t event_x = pf_crossing_key(edge, width, sample_y, &on_center, stats);
    events[event_count] = (pf_scan_event){event_x, edge->polygon_index, PF_EVENT_TOGGLE};
    ++event_count;
    if (on_center)
    {
        event_count = pf_append_boundary(events, event_count, edge->polygon_index, event_x, event_x + 1);
    }
    return event_count;
}

/*
 * 覆盖优先级比较：层更深者优先；同深度 HOLE 优先；再按环 ID 较小者。
 * 只返回候选者的索引，标签由调用者按 PAINT/HOLE 取 class_id 或 0。
 */
static inline size_t pf_choose_winner(const pf_polygon *polygons, const pf_scan_state *states, size_t first_index, size_t second_index)
{
    if (first_index == PF_NO_INDEX)
    {
        return second_index;
    }
    if (second_index == PF_NO_INDEX)
    {
        return first_index;
    }
    if (states[first_index].depth != states[second_index].depth)
    {
        return states[first_index].depth > states[second_index].depth ? first_index : second_index;
    }
    if (polygons[first_index].operation != polygons[second_index].operation)
    {
        return polygons[first_index].operation == PF_OPERATION_HOLE ? first_index : second_index;
    }
    return polygons[first_index].id < polygons[second_index].id ? first_index : second_index;
}

/* 每个未定深度的节点至多沿父链访问两次：先找已知祖先，再逆着深度值回填。
 * 父索引已通过验证且无环，SIZE_MAX 为根的父索引及未定深度标记。 */
/*
 * 预先计算父链深度与父索引，供扫描阶段做 O(1) 的优先级比较。
 * 根的多边形深度为 0，父索引为 PF_NO_INDEX。
 */
static inline void pf_prepare_depths(size_t polygon_count, const size_t *parent_indices,
                                      pf_scan_state *states, pf_cost_stats *stats)
{
    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        states[polygon_index] = (pf_scan_state){PF_NO_INDEX, 0, false};
    }
    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        size_t ancestor_index = polygon_index;
        size_t unknown_count = 0;
        while (ancestor_index != PF_NO_INDEX && states[ancestor_index].depth == PF_NO_INDEX)
        {
            ++unknown_count;
            PF_STATS_ADD(stats, parent_steps, 1);
            ancestor_index = parent_indices[ancestor_index];
        }
        if (unknown_count == 0)
        {
            continue;
        }
        size_t depth = ancestor_index == PF_NO_INDEX ? unknown_count - 1 :
                       states[ancestor_index].depth + unknown_count;
        size_t current_index = polygon_index;
        for (size_t remaining = unknown_count; remaining > 0; --remaining)
        {
            states[current_index].depth = depth;
            PF_STATS_ADD(stats, parent_steps, 1);
            current_index = parent_indices[current_index];
            if (remaining > 1)
            {
                --depth;
            }
        }
    }
}

#endif
