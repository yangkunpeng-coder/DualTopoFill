#ifndef DTF_WORKSPACE_INTERNAL_H
#define DTF_WORKSPACE_INTERNAL_H

#include "dualtopofill.h"
#include "dualtopofill_scan.h"

#include <stdbool.h>
#include <stddef.h>

#include "geometry_validation_internal.h"
#include "workspace_common.h"

/* 完整流程的工作区视图：验证区在前，扫描区紧随其后，
 * 扫描区直接复用验证阶段产生的父索引。 */
typedef struct dtf_workspace_layout
{
    pf_validation_workspace validation;
    dtf_scan_workspace scan;
    size_t required_bytes;
} dtf_workspace_layout;

/** 根据公开的 P、E、H 计数建立工作区视图；不清零、不分配内存。 */
pf_status dtf_workspace_layout_init(
    dtf_workspace_layout *layout,
    void *memory,
    size_t capacity,
    size_t polygon_count,
    size_t total_vertex_count,
    size_t image_height);

/* 从 prefix 偏移处切分扫描区；end 返回本次切分结束的字节偏移。 */
pf_status dtf_scan_layout_init(
    dtf_scan_workspace *scan, void *memory, size_t capacity, size_t prefix,
    size_t polygon_count, size_t total_vertex_count, size_t height, size_t *end);

#endif
