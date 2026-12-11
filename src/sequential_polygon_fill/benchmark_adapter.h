/*
 * benchmark_adapter.h — 评测宿主的名字适配层
 *
 * 与 dualtopofill/benchmark_adapter.h 对称，把 benchmark_* 入口映射到
 * SequentialPolygonFill 的实现，使同一份宿主源码可以作为基线对照编译。
 */
#ifndef SPF_BENCHMARK_ADAPTER_H
#define SPF_BENCHMARK_ADAPTER_H
#include "workspace_internal.h"
typedef spf_workspace_layout benchmark_workspace_layout;
#define benchmark_workspace_size spf_workspace_size
#define benchmark_workspace_layout_init spf_workspace_layout_init
#define benchmark_validate_internal pf_validate_geometry_layout
#define benchmark_scan_execute sequential_polygon_fill_execute
#define benchmark_scan_workspace_size spf_scan_workspace_size
#define benchmark_scan_layout_init spf_scan_layout_init
#define benchmark_rasterize_validated spf_rasterize_validated
#endif
