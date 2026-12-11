#ifndef PF_COST_STATS_H
#define PF_COST_STATS_H

#include <stddef.h>
#include <stdint.h>

/* 仅实验构建启用；计数器属于调用者，不使用可变全局变量。
 * 计数为 uint64_t 饱和累加，超过可表示范围时不再增加。 */
#ifndef POLYGON_FILL_ENABLE_COST_STATS
#define POLYGON_FILL_ENABLE_COST_STATS 0
#endif

/* 计数器按阶段分组：验证阶段的包围盒/边测试、扫描阶段的边与事件、
 * 写入阶段的跨度与像素计数。评测报告按这些名字取原始计数。 */
typedef struct pf_cost_stats
{
    /* 验证阶段 */
    uint64_t ring_x_pairs;
    uint64_t polygon_x_pairs;
    uint64_t polygon_box_pairs;
    uint64_t segment_tests;
    uint64_t orientation_calls;
    uint64_t exact_fallbacks;
    uint64_t parent_steps;
    uint64_t id_comparisons;
    /* 扫描阶段 */
    uint64_t edges_built;
    uint64_t scan_rows;
    uint64_t active_edges;
    uint64_t peak_active_edges;
    uint64_t vertical_shortcuts;
    uint64_t crossing_searches;
    uint64_t crossing_fallbacks;
    uint64_t crossing_predicates;
    uint64_t events;
    uint64_t sort_comparisons;
    uint64_t event_groups;
    /* 写入阶段 */
    uint64_t candidate_updates;
    uint64_t tree_comparisons;
    uint64_t spans;
    uint64_t pixel_writes;
    uint64_t clear_writes;
} pf_cost_stats;

#if POLYGON_FILL_ENABLE_COST_STATS
/* 饱和累加：超出 uint64 可表示范围后不再增长，避免统计回绕。 */
static inline void pf_cost_add(uint64_t *counter, uint64_t amount)
{
    *counter = amount > UINT64_MAX - *counter ? UINT64_MAX : *counter + amount;
}
#define PF_STATS_ADD(stats, member, amount) \
    do \
    { \
        if ((stats) != NULL) \
        { \
            pf_cost_add(&(stats)->member, (uint64_t)(amount)); \
        } \
    } \
    while (0)
#define PF_STATS_MAX(stats, member, amount) \
    do \
    { \
        if ((stats) != NULL && (uint64_t)(amount) > (stats)->member) \
        { \
            (stats)->member = (uint64_t)(amount); \
        } \
    } \
    while (0)
#define PF_SCAN_STATS(workspace) ((workspace)->stats)
#define PF_COST_ADD(workspace, member, amount) PF_STATS_ADD((workspace)->stats, member, amount)
#define PF_COST_MAX(workspace, member, amount) PF_STATS_MAX((workspace)->stats, member, amount)
#else
#define PF_STATS_ADD(stats, member, amount) ((void)(stats))
#define PF_SCAN_STATS(workspace) ((pf_cost_stats *)NULL)
#define PF_COST_ADD(workspace, member, amount) ((void)(workspace))
#define PF_COST_MAX(workspace, member, amount) ((void)(workspace))
#endif

#endif
