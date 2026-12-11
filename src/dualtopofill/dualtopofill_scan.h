#ifndef DTF_SCAN_CORE_H
#define DTF_SCAN_CORE_H

#include "raster_write.h"
#include "cost_stats.h"

#include "scan_types.h"

/* Flags combine independent flips and a closed point candidate. */
enum { DTF_PLUS = 1, DTF_MINUS = 2, DTF_POINT = 4 };
typedef struct dtf_event {
    size_t column;
    size_t encoded;
} dtf_event;
/* H row heads, E edges, 2E events, 2E scratch, 2E counters, P depth states.
 * Parent indices survive validation; all other arrays may reuse validation storage. */
static inline dtf_event event_make(size_t column,size_t edge_index,unsigned int flags) { return (dtf_event){column,(edge_index<<3)|flags}; }
/* 从事件编码中取出边索引。 */
static inline size_t event_index(dtf_event event) { return event.encoded>>3; }
/* 从事件编码中取出低 3 位标志（PLUS/MINUS/POINT）。 */
static inline unsigned int event_flags(dtf_event event) { return (unsigned int)(event.encoded&7u); }
typedef struct dtf_edge_cache { size_t valid_until_row; uint64_t key; union { struct { int32_t start_x2, start_y2, delta_x, delta_y; }; double slope; }; } dtf_edge_cache;
/* Dense heads only when H <= 2V, otherwise use an edge-linked schedule. */
static inline bool dtf_dense_schedule(size_t height, size_t vertex_count) { return height/2u + height%2u <= vertex_count; }
typedef struct dtf_scan_workspace
{
    const size_t *parent_indices; /* 已验证的父索引，根为 SIZE_MAX。 */
    size_t *row_heads;
    pf_scan_edge *edges;
    dtf_edge_cache *edge_cache;
    dtf_event *events;
    dtf_event *radix_events;
    size_t *radix_counts;
    pf_scan_state *states;
#if POLYGON_FILL_ENABLE_COST_STATS
    pf_cost_stats *stats;
#endif
} dtf_scan_workspace;

/**
 * 对已通过 dtf_validate 的完整集合执行一次全局扫描。
 * writer 已初始化，输出宽高与验证一致，背景为零，输入与工作区及输出不重叠。
 * 工作区满足上述容量、对齐、生命周期与不重叠契约；不保留指针。
 * 不分配内存，不返回运行时错误；所有输出通过 pf_write_span。
 * 本接口为内部扫描入口，不属于公共 API。
 */
void dtf_scan_execute(const pf_polygon *polygons, size_t polygon_count,
                      pf_span_writer *writer, dtf_scan_workspace *workspace);

#endif
