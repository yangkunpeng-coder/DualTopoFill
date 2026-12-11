/*
 * benchmark_adapter.h — 评测宿主的名字适配层
 *
 * compare/ 下的宿主源码要能同时编译进两种算法，因此这里用宏把这些
 * benchmark_* 入口统一映射到 DualTopoFill 的实现。宿主代码只认
 * benchmark_* 这一套名字，看不到具体算法。
 */
#ifndef DTF_BENCHMARK_ADAPTER_H
#define DTF_BENCHMARK_ADAPTER_H
#include "workspace_internal.h"
typedef dtf_workspace_layout benchmark_workspace_layout;
#define benchmark_workspace_size dtf_workspace_size
#define benchmark_workspace_layout_init dtf_workspace_layout_init
#define benchmark_validate_internal pf_validate_geometry_layout
#define benchmark_scan_execute dtf_scan_execute
#define benchmark_scan_workspace_size dtf_scan_workspace_size
#define benchmark_scan_layout_init dtf_scan_layout_init
#define benchmark_rasterize_validated dtf_rasterize_validated
#define benchmark_public_workspace_size dtf_workspace_size
#define benchmark_public_validate dtf_validate
#define benchmark_public_rasterize dtf_rasterize
#endif
