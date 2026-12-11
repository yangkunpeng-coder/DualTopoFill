#ifndef SPF_SCAN_CORE_H
#define SPF_SCAN_CORE_H

#include "raster_write.h"
#include "cost_stats.h"

#include "scan_types.h"

/**
 * 调用者提供各类型的自然对齐、互不重叠的工作区，均无需事先清零。
 * E 为总顶点数，P 为多边形数，H 为图像高度。
 * row_heads: H；edges: E；events: 3E；states: P；tree: 2P。
 * parent_indices: P，来自同一输入的验证阶段；不得与可写数组重叠。
 * E、P 为零时对应数组可为空。所有尺寸乘法须由初始化层验证。
 */
typedef struct spf_scan_workspace
{
    const size_t *parent_indices; /* 已验证的父索引，根为 SIZE_MAX。 */
    size_t *row_heads;
    pf_scan_edge *edges;
    pf_scan_event *events;
    pf_scan_state *states;
    size_t *tree;
#if POLYGON_FILL_ENABLE_COST_STATS
    pf_cost_stats *stats;
#endif
} spf_scan_workspace;

/** 逐环顺序覆盖基线；已验证输入及调用者工作区，允许重复写入。 */
void sequential_polygon_fill_execute(const pf_polygon *polygons, size_t polygon_count,
                     pf_span_writer *writer, spf_scan_workspace *workspace);
#endif
