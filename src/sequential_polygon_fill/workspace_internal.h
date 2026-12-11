#ifndef SPF_WORKSPACE_INTERNAL_H
#define SPF_WORKSPACE_INTERNAL_H

#include "sequential_polygon_fill_api.h"
#include "sequential_polygon_fill.h"

#include <stdbool.h>
#include <stddef.h>

#include "geometry_validation_internal.h"
#include "workspace_common.h"

/* 完整流程的工作区视图：验证区在前，扫描区紧随其后，
 * 扫描区直接复用验证阶段产生的父索引。 */
typedef struct spf_workspace_layout
{
    pf_validation_workspace validation;
    spf_scan_workspace scan;
    size_t required_bytes;
} spf_workspace_layout;

/** 根据公开的 P、E、H 计数建立工作区视图；不清零、不分配内存。 */
pf_status spf_workspace_layout_init(
    spf_workspace_layout *layout,
    void *memory,
    size_t capacity,
    size_t polygon_count,
    size_t total_vertex_count,
    size_t image_height);

/* 从 prefix 偏移处切分扫描区；end 返回本次切分结束的字节偏移。 */
pf_status spf_scan_layout_init(
    spf_scan_workspace *scan, void *memory, size_t capacity, size_t prefix,
    size_t polygon_count, size_t total_vertex_count, size_t height, size_t *end);

#endif
