#ifndef PF_GEOMETRY_VALIDATION_INTERNAL_H
#define PF_GEOMETRY_VALIDATION_INTERNAL_H

#include "geometry_validation.h"
#include "cost_stats.h"
#include <stdbool.h>

typedef struct pf_polygon_index
{
    uint32_t id;
    size_t item_index;
} pf_polygon_index;

typedef struct pf_bounding_box
{
    double min_x;
    double max_x;
    double min_y;
    double max_y;
    size_t item_index;
} pf_bounding_box;

typedef struct pf_validation_workspace
{
    pf_polygon_index *ids;
    size_t *parents;
    pf_bounding_box *boxes;
    pf_bounding_box *edges;
    pf_point *cuts;
#if POLYGON_FILL_ENABLE_COST_STATS
    pf_cost_stats *stats;
#endif
} pf_validation_workspace;

struct pf_validated_geometry
{
    const pf_validated_geometry *identity;
    const pf_polygon *polygons;
    const size_t *parents;
    size_t polygon_count;
    size_t total_vertex_count;
    size_t width;
    size_t height;
    size_t retained_bytes;
};

typedef union pf_validation_alignment_types
{
    pf_validated_geometry context;
    pf_polygon_index id;
    pf_bounding_box box;
    pf_point point;
    size_t parent;
} pf_validation_alignment_types;

/* 切分验证工作区；prefix 允许上层先预留一段内存。 */
pf_status pf_validation_layout_init(
    pf_validation_workspace *layout, void *memory, size_t capacity,
    size_t polygon_count, size_t total_vertex_count, size_t prefix,
    size_t *retained_end, size_t *validation_end);

/* 主验证入口：共同前置 + 两两关系判定。 */
pf_status pf_validate_geometry_layout(
    const pf_polygon *polygons,
    size_t polygon_count,
    size_t width,
    size_t height,
    pf_validation_workspace *workspace,
    pf_error *error);

/* 填写错误详情并返回状态码。 */
pf_status pf_set_error(pf_error *error, pf_error_code code, uint32_t polygon_id,
                       uint32_t related_polygon_id, size_t point_index, pf_status status);

/* Status-only errors from capacity, alignment and raster checks. */
pf_status pf_api_status(pf_status status, pf_error *error);

/* 已验证上下文的有效性判定（magic 与保留区大小一致）。 */
static inline bool pf_context_is_valid(const pf_validated_geometry *validated)
{
    return validated != NULL && validated->identity == validated;
}

#endif
