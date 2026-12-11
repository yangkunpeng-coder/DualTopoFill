#ifndef PF_GEOMETRY_PREDICATES_H
#define PF_GEOMETRY_PREDICATES_H

#include "polygon_fill_types.h"
#include "cost_stats.h"
#include <stdbool.h>

/**
 * 返回 (end_point-start_point) × (sample-start_point) 的符号（-1、0、1）。
 * 输入须满足 P0 的 binary64、有限非负坐标及最近舍入、逐步下溢及逐运算 double 舍入契约。
 * 与几何验证器共享精确回退，避免边界语义不一致。
 */
int pf_orientation(pf_point start_point, pf_point end_point, pf_point sample);

#if POLYGON_FILL_ENABLE_COST_STATS
int pf_orientation_counted(pf_point start_point, pf_point end_point, pf_point sample, pf_cost_stats *stats);
#endif

/* 精确比较或定位双端点的数学中点；不先舍入中点坐标。 */
/* 精确比较两点中点与坐标的大小，不先把中点舍入。 */
int pf_compare_midpoint(double first, double second, double coordinate);
bool pf_exact_midpoint(double first, double second, double *midpoint);
/* 双采样点版本的方向判定：两个采样点的中点参与比较，供边界接触分类使用。 */
int pf_orientation_midpoint(pf_point start_point, pf_point end_point,
                                pf_point first_sample, pf_point second_sample, pf_cost_stats *stats);

/* 按 binary64 全序比较，-0 与 +0 视为相等。 */
static inline int pf_compare_double(double left, double right)
{
    return (left > right) - (left < right);
}

#endif
