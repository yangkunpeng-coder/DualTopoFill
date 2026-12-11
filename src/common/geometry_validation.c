/*
 * geometry_validation.c — 几何与拓扑验证
 *
 * 这是两种算法共用的入口验证：环点数、坐标有限性、简单性（自交）、
 * 面积非零、父子声明、HOLE 严格包含、独立多边形内部不重叠。
 *
 * 验证同时把结果写进工作区：排序后的多边形 ID 索引、父索引数组，
 * 供后续扫描直接复用，避免再算一遍。失败时通过 pf_set_error 记录首个
 * 违规关系及其位置；多处违规时不保证报告顺序稳定。
 */

#include "geometry_validation_internal.h"
#include "geometry_predicates.h"
#include "workspace_common.h"

#include <float.h>
#include <math.h>

typedef enum point_location
{
    POINT_OUTSIDE = 0,
    POINT_INSIDE = 1,
    POINT_BOUNDARY = 2
} point_location;

typedef enum polygon_relation_kind
{
    POLYGON_DISJOINT_OR_CONTACT = 0,
    POLYGON_FIRST_INSIDE_SECOND,
    POLYGON_SECOND_INSIDE_FIRST,
    POLYGON_OVERLAP,
    POLYGON_IDENTICAL
} polygon_relation_kind;


/* 坐标逐位相等；用于检测重复的连续顶点。 */
static bool points_equal(pf_point first, pf_point second)
{
    return first.x == second.x && first.y == second.y;
}

/* 包围盒用的最小值；不处理 NaN，坐标有限性已由前置检查保证。 */
static double min_coord(double first, double second)
{
    return first < second ? first : second;
}

/* 包围盒用的最大值；不处理 NaN，坐标有限性已由前置检查保证。 */
static double max_coord(double first, double second)
{
    return first > second ? first : second;
}

/*
 * 判断点是否落在线段上（含两端）。只用于边界接触分类，
 * 依赖的中点比较走精确路径，不做容差放宽。
 */
static bool point_on_segment(pf_point start_point, pf_point end_point, pf_point sample, pf_cost_stats *stats)
{
    return sample.x >= min_coord(start_point.x, end_point.x) && sample.x <= max_coord(start_point.x, end_point.x) &&
           sample.y >= min_coord(start_point.y, end_point.y) && sample.y <= max_coord(start_point.y, end_point.y) &&
           pf_orientation_midpoint(start_point, end_point, sample, sample, stats) == 0;
}

/* 由一对点构造轴对齐包围盒，item_index 记住它属于哪个对象。 */
static pf_bounding_box make_box(pf_point first, pf_point second, size_t item_index)
{
    const pf_bounding_box box = {min_coord(first.x, second.x), max_coord(first.x, second.x),
                                  min_coord(first.y, second.y), max_coord(first.y, second.y), item_index};
    return box;
}

/* 轴对齐包围盒相交判定；开区间比较，仅在边重叠时仍算相交。 */
static bool pf_boxes_intersect(pf_bounding_box first, pf_bounding_box second)
{
    return first.min_x <= second.max_x && second.min_x <= first.max_x &&
           first.min_y <= second.max_y && second.min_y <= first.max_y;
}

/* 按包围盒 min_x 升序排序，供扫描线式配对筛选。 */
static int compare_box_x(const void *left, const void *right)
{
    const pf_bounding_box *left_box = left;
    const pf_bounding_box *right_box = right;
    return pf_compare_double(left_box->min_x, right_box->min_x);
}

/* 先按 x 再按 y 升序，用于射线穿越与重复点检测。 */
static int compare_points(const void *left, const void *right)
{
    const pf_point *left_point = left;
    const pf_point *right_point = right;
    const int x_order = pf_compare_double(left_point->x, right_point->x);
    return x_order != 0 ? x_order : pf_compare_double(left_point->y, right_point->y);
}

/* 原地堆排序不申请内存；按对象表示交换，不改变有效类型。 */
static void swap_items(unsigned char *left, unsigned char *right, size_t item_size)
{
    for (size_t byte_index = 0; byte_index < item_size; ++byte_index)
    {
        const unsigned char value = left[byte_index];
        left[byte_index] = right[byte_index];
        right[byte_index] = value;
    }
}

/* 通用堆下沉，元素按字节交换以保持有效类型。 */
static void sift_down(unsigned char *base, size_t root, size_t count, size_t item_size,
                      int (*compare)(const void *, const void *))
{
    while (root < count / 2u)
    {
        size_t child = root * 2u + 1u;
        unsigned char *root_item = base + root * item_size;
        unsigned char *child_item = base + child * item_size;
        if (child + 1u < count && compare(child_item, base + (child + 1u) * item_size) < 0)
        {
            ++child;
            child_item = base + child * item_size;
        }
        if (compare(root_item, child_item) >= 0)
        {
            break;
        }
        swap_items(root_item, child_item, item_size);
        root = child;
    }
}

/* 原地堆排序：不申请内存，元素大小与比较器由调用者给出。 */
static void heap_sort(void *items, size_t count, size_t item_size, int (*compare)(const void *, const void *))
{
    unsigned char *base = items;
    for (size_t start = count / 2u; start > 0; --start)
    {
        sift_down(base, start - 1u, count, item_size, compare);
    }
    for (size_t end = count; end > 1u; --end)
    {
        swap_items(base, base + (end - 1u) * item_size, item_size);
        sift_down(base, 0, end - 1u, item_size, compare);
    }
}

/* 返回环上第 edge_index 条边的终点（闭合环，末边回到首点）。 */
static pf_point edge_end(const pf_polygon *polygon, size_t edge_index)
{
    return polygon->points[(edge_index + 1u) % polygon->point_count];
}

typedef enum segment_relation_kind
{
    SEGMENT_DISJOINT = 0,
    SEGMENT_CONTACT = 1,
    SEGMENT_CROSSING = 2
} segment_relation_kind;

/* 真正穿越与端点/共线接触分开；接触处的内外状态由分段判定。 */
static segment_relation_kind segment_relation(pf_point first_start, pf_point first_end,
                                              pf_point second_start, pf_point second_end, pf_cost_stats *stats)
{
    PF_STATS_ADD(stats, segment_tests, 1);
    if (!pf_boxes_intersect(make_box(first_start, first_end, 0), make_box(second_start, second_end, 0)))
    {
        return SEGMENT_DISJOINT;
    }
    const int first_start_side = pf_orientation_midpoint(second_start, second_end, first_start, first_start, stats);
    const int first_end_side = pf_orientation_midpoint(second_start, second_end, first_end, first_end, stats);
    const int second_start_side = pf_orientation_midpoint(first_start, first_end, second_start, second_start, stats);
    const int second_end_side = pf_orientation_midpoint(first_start, first_end, second_end, second_end, stats);
    if (first_start_side * first_end_side < 0 && second_start_side * second_end_side < 0)
    {
        return SEGMENT_CROSSING;
    }
    const bool contact = (second_start_side == 0 && point_on_segment(first_start, first_end, second_start, stats)) ||
                         (second_end_side == 0 && point_on_segment(first_start, first_end, second_end, stats)) ||
                         (first_start_side == 0 && point_on_segment(second_start, second_end, first_start, stats)) ||
                         (first_end_side == 0 && point_on_segment(second_start, second_end, first_end, stats));
    return contact ? SEGMENT_CONTACT : SEGMENT_DISJOINT;
}

/* 按边包围盒左端排序，仅检查 X、Y 投影可能相交的非邻接边。 */
static bool is_simple_ring(const pf_polygon *polygon, pf_bounding_box *edges, pf_cost_stats *stats)
{
    const size_t edge_count = polygon->point_count;
    for (size_t edge_index = 0; edge_index < edge_count; ++edge_index)
    {
        const pf_point start_point = polygon->points[edge_index];
        const pf_point end_point = edge_end(polygon, edge_index);
        const pf_point next_point = edge_end(polygon, (edge_index + 1u) % edge_count);
        if (points_equal(start_point, end_point))
        {
            return false;
        }
        if (pf_orientation_midpoint(start_point, end_point, next_point, next_point, stats) == 0 &&
            (point_on_segment(start_point, end_point, next_point, stats) || point_on_segment(end_point, next_point, start_point, stats)))
        {
            return false;
        }
        edges[edge_index] = make_box(start_point, end_point, edge_index);
    }
    heap_sort(edges, edge_count, sizeof(*edges), compare_box_x);
    for (size_t first_index = 0; first_index < edge_count; ++first_index)
    {
        for (size_t second_index = first_index + 1u;
             second_index < edge_count && edges[second_index].min_x <= edges[first_index].max_x; ++second_index)
        {
            PF_STATS_ADD(stats, ring_x_pairs, 1);
            const size_t first_edge = edges[first_index].item_index;
            const size_t second_edge = edges[second_index].item_index;
            if ((first_edge + 1u) % edge_count == second_edge || (second_edge + 1u) % edge_count == first_edge ||
                !pf_boxes_intersect(edges[first_index], edges[second_index]))
            {
                continue;
            }
            if (segment_relation(polygon->points[first_edge], edge_end(polygon, first_edge),
                                 polygon->points[second_edge], edge_end(polygon, second_edge), stats) != SEGMENT_DISJOINT)
            {
                return false;
            }
        }
    }
    return true;
}

/*
 * 判断采样点相对某个环的位置（内部/外部/边界）。
 *
 * 采样点取两点中点，避免正好落在顶点上；调用者因此只需处理
 * "严格内部"和"外部"两种布尔结论。环退化为零面积时由前置检查拦下。
 */
static point_location pf_locate_midpoint(const pf_polygon *polygon, pf_point first_sample, pf_point second_sample, pf_cost_stats *stats)
{
    bool inside = false;
    for (size_t edge_index = 0; edge_index < polygon->point_count; ++edge_index)
    {
        const pf_point start_point = polygon->points[edge_index];
        const pf_point end_point = edge_end(polygon, edge_index);
        const int start_y_order = pf_compare_midpoint(first_sample.y, second_sample.y, start_point.y);
        const int end_y_order = pf_compare_midpoint(first_sample.y, second_sample.y, end_point.y);
        if (start_y_order * end_y_order > 0)
        {
            continue;
        }
        const int side = pf_orientation_midpoint(start_point, end_point, first_sample, second_sample, stats);
        if (side == 0 && pf_compare_midpoint(first_sample.x, second_sample.x, min_coord(start_point.x, end_point.x)) >= 0 &&
            pf_compare_midpoint(first_sample.x, second_sample.x, max_coord(start_point.x, end_point.x)) <= 0)
        {
            return POINT_BOUNDARY;
        }
        if ((start_y_order >= 0) != (end_y_order >= 0) && side * pf_compare_double(end_point.y, start_point.y) > 0)
        {
            inside = !inside;
        }
    }
    return inside ? POINT_INSIDE : POINT_OUTSIDE;
}

#define PF_LOCATION_OUTSIDE (1u << POINT_OUTSIDE)
#define PF_LOCATION_INSIDE (1u << POINT_INSIDE)

/* 真正穿越已排除。每条边按接触端点切分，开段内相对另一环的状态恒定。
 * cuts 容量至少为另一环顶点数加 2；排序使用字典序，在直线段上与参数顺序一致。 */
static unsigned boundary_flags(const pf_polygon *polygon, const pf_polygon *other, pf_point *cuts, pf_cost_stats *stats)
{
    unsigned flags = 0;
    for (size_t edge_index = 0; edge_index < polygon->point_count; ++edge_index)
    {
        const pf_point start_point = polygon->points[edge_index];
        const pf_point end_point = edge_end(polygon, edge_index);
        size_t cut_count = 2;
        cuts[0] = start_point;
        cuts[1] = end_point;
        for (size_t point_index = 0; point_index < other->point_count; ++point_index)
        {
            if (point_on_segment(start_point, end_point, other->points[point_index], stats))
            {
                cuts[cut_count] = other->points[point_index];
                ++cut_count;
            }
        }
        heap_sort(cuts, cut_count, sizeof(*cuts), compare_points);
        size_t unique_count = 1;
        for (size_t cut_index = 1; cut_index < cut_count; ++cut_index)
        {
            if (!points_equal(cuts[unique_count - 1u], cuts[cut_index]))
            {
                cuts[unique_count] = cuts[cut_index];
                ++unique_count;
            }
        }
        for (size_t cut_index = 0; cut_index < unique_count; ++cut_index)
        {
            flags |= 1u << (unsigned)pf_locate_midpoint(other, cuts[cut_index], cuts[cut_index], stats);
            if (cut_index + 1u < unique_count)
            {
                flags |= 1u << (unsigned)pf_locate_midpoint(other, cuts[cut_index], cuts[cut_index + 1u], stats);
            }
        }
        if ((flags & (PF_LOCATION_OUTSIDE | PF_LOCATION_INSIDE)) == (PF_LOCATION_OUTSIDE | PF_LOCATION_INSIDE))
        {
            break;
        }
    }
    return flags;
}

/*
 * 填写错误详情并原样返回状态码，便于调用点写成 return pf_set_error(...)。
 * error 允许为 NULL，此时只返回状态。
 */
pf_status pf_set_error(pf_error *error, pf_error_code code, uint32_t polygon_id,
                            uint32_t related_polygon_id, size_t point_index, pf_status status)
{
    if (error != NULL)
    {
        error->code = code;
        error->polygon_id = polygon_id;
        error->related_polygon_id = related_polygon_id;
        error->point_index = point_index;
    }
    return status;
}


/* qsort 比较器：按多边形 ID 升序。 */
static int compare_ids(const void *left, const void *right)
{
    const pf_polygon_index *left_id = left;
    const pf_polygon_index *right_id = right;
    return (left_id->id > right_id->id) - (left_id->id < right_id->id);
}

/* 在已排序的 ID 表里二分查找，返回数组下标；找不到返回哨兵值。 */
static size_t find_polygon_index(const pf_polygon_index *polygon_ids, size_t count, uint32_t id)
{
    size_t lower = 0;
    size_t upper = count;

    while (lower < upper)
    {
        const size_t middle = lower + (upper - lower) / 2u;
        if (polygon_ids[middle].id < id)
        {
            lower = middle + 1u;
        }
        else
        {
            upper = middle;
        }
    }
    return lower < count && polygon_ids[lower].id == id ? polygon_ids[lower].item_index : PF_NO_POINT_INDEX;
}

/*
 * 检测两个多边形边界是否相交或相切。
 *
 * 返回 true 表示存在真正的交叉（内部重叠的必要条件）；
 * *touch 单独记录"只在边界接触"，后续要用来拒绝 HOLE 贴边。
 */
static bool pf_polygon_contacts(const pf_polygon *first, const pf_polygon *second, bool *touch, pf_cost_stats *stats)
{
    *touch = false;
    for (size_t first_index = 0; first_index < first->point_count; ++first_index)
    {
        for (size_t second_index = 0; second_index < second->point_count; ++second_index)
        {
            const segment_relation_kind relation = segment_relation(first->points[first_index], edge_end(first, first_index),
                                                                    second->points[second_index], edge_end(second, second_index), stats);
            if (relation == SEGMENT_CROSSING)
            {
                return true;
            }
            if (relation == SEGMENT_CONTACT)
            {
                *touch = true;
            }
        }
    }
    return false;
}

/*
 * 边界存在接触时，用两侧各自的"边界点相对另一环的位置"标志汇总关系。
 * 全在内部 -> 完全相同；一侧从未外出 -> 该侧被包含；
 * 两侧都既有内部也有外部 -> 内部重叠。
 */
static polygon_relation_kind pf_classify_boundaries(const pf_polygon *first, const pf_polygon *second,
                                              pf_point *cuts, pf_cost_stats *stats)
{
    const unsigned first_flags = boundary_flags(first, second, cuts, stats);
    const unsigned second_flags = boundary_flags(second, first, cuts, stats);
    const bool first_outside = (first_flags & PF_LOCATION_OUTSIDE) != 0;
    const bool second_outside = (second_flags & PF_LOCATION_OUTSIDE) != 0;
    if (!first_outside && !second_outside)
    {
        return POLYGON_IDENTICAL;
    }
    if (!first_outside)
    {
        return POLYGON_FIRST_INSIDE_SECOND;
    }
    if (!second_outside)
    {
        return POLYGON_SECOND_INSIDE_FIRST;
    }
    if ((first_flags & PF_LOCATION_INSIDE) != 0 || (second_flags & PF_LOCATION_INSIDE) != 0)
    {
        return POLYGON_OVERLAP;
    }
    return POLYGON_DISJOINT_OR_CONTACT;
}


/*
 * 共同前置验证：逐个检查环的点数、坐标有限性、简单性、面积、类别与父声明，
 * 同时建立排序后的 ID 索引、父索引和包围盒，之后的关系判定只做组合检查。
 */
static pf_status pf_validate_common(
    const pf_polygon *polygons,
    size_t polygon_count,
    size_t width,
    size_t height,
    pf_validation_workspace *workspace,
    pf_error *error)
{
    pf_polygon_index *polygon_ids;
    size_t *parent_indices;
    pf_bounding_box *polygon_boxes;
    pf_bounding_box *edge_boxes;
    pf_cost_stats *stats = NULL;
#if POLYGON_FILL_ENABLE_COST_STATS
    if (workspace != NULL)
    {
        stats = workspace->stats;
    }
#endif

    pf_set_error(error, PF_ERROR_NONE, PF_NO_POLYGON_ID, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX, PF_STATUS_OK);
    if (workspace == NULL || (polygon_count > 0 &&
        (workspace->ids == NULL || workspace->parents == NULL || workspace->boxes == NULL ||
         workspace->cuts == NULL)))
    {
        return pf_set_error(error, PF_ERROR_INVALID_ARGUMENT, PF_NO_POLYGON_ID, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                         PF_STATUS_INVALID_ARGUMENT);
    }
    if (FLT_RADIX != 2 || DBL_MANT_DIG != 53 || DBL_MAX_EXP != 1024 || DBL_MIN_EXP != -1021)
    {
        return pf_set_error(error, PF_ERROR_NUMERIC_FORMAT_UNSUPPORTED, PF_NO_POLYGON_ID, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                         PF_STATUS_UNSUPPORTED_NUMERIC_FORMAT);
    }
    if (width == 0 || height == 0 ||
        (double)width > 4503599627370496.0 ||
        (double)height > 4503599627370496.0 ||
        (polygon_count > 0 && polygons == NULL))
    {
        return pf_set_error(error, PF_ERROR_INVALID_ARGUMENT, PF_NO_POLYGON_ID, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                         PF_STATUS_INVALID_ARGUMENT);
    }
    if (width > SIZE_MAX / height || width * height > SIZE_MAX / sizeof(uint32_t))
    {
        return pf_set_error(error, PF_ERROR_SIZE_OVERFLOW, PF_NO_POLYGON_ID, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                         PF_STATUS_SIZE_OVERFLOW);
    }
    if (polygon_count == 0)
    {
        return PF_STATUS_OK;
    }

    polygon_ids = workspace->ids;
    parent_indices = workspace->parents;
    polygon_boxes = workspace->boxes;
    edge_boxes = workspace->edges;

    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        const pf_polygon *polygon = &polygons[polygon_index];

        if (polygon->id == 0 || polygon->id == PF_NO_POLYGON_ID)
        {
            return pf_set_error(error, PF_ERROR_INVALID_POLYGON_ID, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }
        polygon_ids[polygon_index].id = polygon->id;
        polygon_ids[polygon_index].item_index = polygon_index;

        if (polygon->operation != PF_OPERATION_PAINT && polygon->operation != PF_OPERATION_HOLE)
        {
            return pf_set_error(error, PF_ERROR_INVALID_OPERATION, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }
        if (polygon->operation == PF_OPERATION_PAINT && polygon->class_id == 0)
        {
            return pf_set_error(error, PF_ERROR_INVALID_CLASS_ID, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }
        if (polygon->point_count < 3)
        {
            return pf_set_error(error, PF_ERROR_TOO_FEW_POINTS, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }
        if (polygon->points == NULL)
        {
            return pf_set_error(error, PF_ERROR_NULL_POINT_ARRAY, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }
        if (polygon->point_count > SIZE_MAX / sizeof(pf_point))
        {
            return pf_set_error(error, PF_ERROR_SIZE_OVERFLOW, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_SIZE_OVERFLOW);
        }
        for (size_t point_index = 0; point_index < polygon->point_count; ++point_index)
        {
            const pf_point point = polygon->points[point_index];
            if (!isfinite(point.x) || !isfinite(point.y))
            {
                return pf_set_error(error, PF_ERROR_NONFINITE_COORDINATE, polygon->id, PF_NO_POLYGON_ID, point_index,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
            if (point.x < 0.0 || point.y < 0.0 ||
                point.x > (double)width || point.y > (double)height)
            {
                return pf_set_error(error, PF_ERROR_COORDINATE_OUT_OF_RANGE, polygon->id, PF_NO_POLYGON_ID, point_index,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
            if (points_equal(point, edge_end(polygon, point_index)))
            {
                return pf_set_error(error, PF_ERROR_DUPLICATE_CONSECUTIVE_POINT,
                                 polygon->id, PF_NO_POLYGON_ID, point_index, PF_STATUS_INVALID_GEOMETRY);
            }
            if (point_index == 0)
            {
                polygon_boxes[polygon_index] = make_box(point, point, polygon_index);
            }
            else
            {
                polygon_boxes[polygon_index].min_x = min_coord(polygon_boxes[polygon_index].min_x, point.x);
                polygon_boxes[polygon_index].max_x = max_coord(polygon_boxes[polygon_index].max_x, point.x);
                polygon_boxes[polygon_index].min_y = min_coord(polygon_boxes[polygon_index].min_y, point.y);
                polygon_boxes[polygon_index].max_y = max_coord(polygon_boxes[polygon_index].max_y, point.y);
            }
        }
    }

    heap_sort(polygon_ids, polygon_count, sizeof(*polygon_ids), compare_ids);
    for (size_t polygon_index = 1; polygon_index < polygon_count; ++polygon_index)
    {
        if (polygon_ids[polygon_index - 1u].id == polygon_ids[polygon_index].id)
        {
            return pf_set_error(error, PF_ERROR_DUPLICATE_POLYGON_ID, polygon_ids[polygon_index].id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }
    }

    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        const pf_polygon *polygon = &polygons[polygon_index];
        bool noncollinear = false;

        for (size_t point_index = 2; point_index < polygon->point_count; ++point_index)
        {
            if (pf_orientation_midpoint(polygon->points[0], polygon->points[1], polygon->points[point_index], polygon->points[point_index], stats))
            {
                noncollinear = true;
                break;
            }
        }
        if (!noncollinear)
        {
            return pf_set_error(error, PF_ERROR_ZERO_AREA, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }
        if (!is_simple_ring(polygon, edge_boxes, stats))
        {
            return pf_set_error(error, PF_ERROR_SELF_INTERSECTION, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }

        parent_indices[polygon_index] = polygon->parent_id == PF_NO_POLYGON_ID ? PF_NO_POINT_INDEX :
                     find_polygon_index(polygon_ids, polygon_count, polygon->parent_id);
        if (polygon->parent_id != PF_NO_POLYGON_ID && parent_indices[polygon_index] == PF_NO_POINT_INDEX)
        {
            return pf_set_error(error, PF_ERROR_PARENT_NOT_FOUND, polygon->id,
                             polygon->parent_id, PF_NO_POINT_INDEX, PF_STATUS_INVALID_GEOMETRY);
        }
        if (parent_indices[polygon_index] == PF_NO_POINT_INDEX && polygon->operation == PF_OPERATION_HOLE)
        {
            return pf_set_error(error, PF_ERROR_ROOT_MUST_PAINT, polygon->id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                             PF_STATUS_INVALID_GEOMETRY);
        }
    }

    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        size_t current = polygon_index;
        for (size_t depth = 0; parent_indices[current] != PF_NO_POINT_INDEX; ++depth)
        {
            if (depth >= polygon_count)
            {
                return pf_set_error(error, PF_ERROR_PARENT_CYCLE, polygons[polygon_index].id, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
            current = parent_indices[current];
        }
    }

    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        if (parent_indices[polygon_index] != PF_NO_POINT_INDEX)
        {
            const pf_bounding_box child = polygon_boxes[polygon_index];
            const pf_bounding_box parent = polygon_boxes[parent_indices[polygon_index]];
            if (child.min_x < parent.min_x || child.max_x > parent.max_x ||
                child.min_y < parent.min_y || child.max_y > parent.max_y)
            {
                return pf_set_error(error, PF_ERROR_CHILD_NOT_STRICTLY_CONTAINED,
                                 polygons[polygon_index].id, polygons[parent_indices[polygon_index]].id, PF_NO_POINT_INDEX,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
        }
    }

    heap_sort(polygon_boxes, polygon_count, sizeof(*polygon_boxes), compare_box_x);
    return PF_STATUS_OK;
}

/*
 * 判定两个多边形的几何关系。
 *
 * 先查边界是否交叉/相切；无接触时利用 Jordan 曲线性质（边界不相交则
 * 每条环相对另一环的位置恒定），只需判断一个点即可确定包含关系。
 */
static polygon_relation_kind polygon_relation(const pf_polygon *first, const pf_polygon *second,
                                              pf_point *cuts, bool *touch, pf_cost_stats *stats)
{
    if (pf_polygon_contacts(first, second, touch, stats))
    {
        return POLYGON_OVERLAP;
    }
    // Jordan 曲线：边界互不相交时，每条环相对于另一环的位置恒定。
    if (!*touch)
    {
        if (pf_locate_midpoint(second, first->points[0], first->points[0], stats) == POINT_INSIDE)
        {
            return POLYGON_FIRST_INSIDE_SECOND;
        }
        if (pf_locate_midpoint(first, second->points[0], second->points[0], stats) == POINT_INSIDE)
        {
            return POLYGON_SECOND_INSIDE_FIRST;
        }
        return POLYGON_DISJOINT_OR_CONTACT;
    }
    return pf_classify_boundaries(first, second, cuts, stats);
}

/* 几何关系策略独立于共同前置验证。 */
/*
 * 主验证入口：共同前置通过后，用包围盒做扫描线式的两两筛选，
 * 只对可能相关的多边形对做精确关系判定。
 *
 * 直接父子关系必须严格包含，兄弟多边形内部必须互斥；由此可推出所有
 * 间接关系，因此不需要再枚举祖先与孙子对。
 */
pf_status pf_validate_geometry_layout(
    const pf_polygon *polygons,
    size_t polygon_count,
    size_t width,
    size_t height,
    pf_validation_workspace *workspace,
    pf_error *error)
{
    const pf_status status = pf_validate_common(polygons, polygon_count, width, height, workspace, error);
    if (status != PF_STATUS_OK || polygon_count == 0)
    {
        return status;
    }
    const size_t *parent_indices = workspace->parents;
    const pf_bounding_box *polygon_boxes = workspace->boxes;
    pf_point *contact_points = workspace->cuts;
    pf_cost_stats *stats = NULL;
#if POLYGON_FILL_ENABLE_COST_STATS
    stats = workspace->stats;
#endif

    for (size_t first_box_index = 0; first_box_index < polygon_count; ++first_box_index)
    {
        for (size_t second_box_index = first_box_index + 1u; second_box_index < polygon_count && polygon_boxes[second_box_index].min_x <= polygon_boxes[first_box_index].max_x; ++second_box_index)
        {
            PF_STATS_ADD(stats, polygon_x_pairs, 1);
            const size_t first_polygon_index = polygon_boxes[first_box_index].item_index;
            const size_t second_polygon_index = polygon_boxes[second_box_index].item_index;
            polygon_relation_kind relation;
            bool touch;
            bool first_is_parent;
            bool second_is_parent;

            if (!pf_boxes_intersect(polygon_boxes[first_box_index], polygon_boxes[second_box_index]))
            {
                continue;
            }
            PF_STATS_ADD(stats, polygon_box_pairs, 1);
            // 直接父子真包含与兄弟内部互斥可推出所有非直接关系。
            first_is_parent = parent_indices[second_polygon_index] == first_polygon_index;
            second_is_parent = parent_indices[first_polygon_index] == second_polygon_index;
            if (!first_is_parent && !second_is_parent)
            {
                if (parent_indices[first_polygon_index] != parent_indices[second_polygon_index])
                {
                    continue;
                }
                const pf_bounding_box first_box = polygon_boxes[first_box_index];
                const pf_bounding_box second_box = polygon_boxes[second_box_index];
                if (first_box.max_x <= second_box.min_x || second_box.max_x <= first_box.min_x ||
                    first_box.max_y <= second_box.min_y || second_box.max_y <= first_box.min_y)
                {
                    continue;
                }
            }
            relation = polygon_relation(&polygons[first_polygon_index], &polygons[second_polygon_index], contact_points, &touch, stats);

            if (relation == POLYGON_IDENTICAL)
            {
                return pf_set_error(error, PF_ERROR_DUPLICATE_GEOMETRY,
                                 polygons[first_polygon_index].id, polygons[second_polygon_index].id, PF_NO_POINT_INDEX,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
            if (relation == POLYGON_OVERLAP)
            {
                return pf_set_error(error, PF_ERROR_INTERIOR_OVERLAP,
                                 polygons[first_polygon_index].id, polygons[second_polygon_index].id, PF_NO_POINT_INDEX,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
            if ((first_is_parent && relation != POLYGON_SECOND_INSIDE_FIRST) || (second_is_parent && relation != POLYGON_FIRST_INSIDE_SECOND))
            {
                return pf_set_error(error, PF_ERROR_CHILD_NOT_STRICTLY_CONTAINED,
                                 polygons[first_polygon_index].id, polygons[second_polygon_index].id, PF_NO_POINT_INDEX,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
            if ((relation == POLYGON_FIRST_INSIDE_SECOND && !second_is_parent) || (relation == POLYGON_SECOND_INSIDE_FIRST && !first_is_parent))
            {
                return pf_set_error(error, PF_ERROR_UNDECLARED_NESTING,
                                 polygons[first_polygon_index].id, polygons[second_polygon_index].id, PF_NO_POINT_INDEX,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
            if (touch && ((parent_indices[first_polygon_index] == second_polygon_index && polygons[first_polygon_index].operation == PF_OPERATION_HOLE) ||
                          (parent_indices[second_polygon_index] == first_polygon_index && polygons[second_polygon_index].operation == PF_OPERATION_HOLE)))
            {
                return pf_set_error(error, PF_ERROR_CHILD_NOT_STRICTLY_CONTAINED,
                                 polygons[first_polygon_index].id, polygons[second_polygon_index].id, PF_NO_POINT_INDEX,
                                 PF_STATUS_INVALID_GEOMETRY);
            }
        }
    }

    return PF_STATUS_OK;
}

/*
 * 把内部状态映射成公共 API 的错误码并写入 error。
 * 几何验证自己的失败已带具体 code，不走这里。
 */
pf_status pf_api_status(pf_status status, pf_error *error)
{
    pf_error_code code;
    switch (status)
    {
    case PF_STATUS_OK: code = PF_ERROR_NONE; break;
    case PF_STATUS_INVALID_RASTER: code = PF_ERROR_INVALID_RASTER; break;
    case PF_STATUS_SIZE_OVERFLOW: code = PF_ERROR_SIZE_OVERFLOW; break;
    case PF_STATUS_INSUFFICIENT_WORKSPACE: code = PF_ERROR_INSUFFICIENT_WORKSPACE; break;
    default: code = PF_ERROR_INVALID_ARGUMENT; break;
    }
    return pf_set_error(error, code, PF_NO_POLYGON_ID, PF_NO_POLYGON_ID, PF_NO_POINT_INDEX, status);
}

/*
 * 切分验证工作区：父索引和 ID 索引位于保留区（扫描阶段继续使用），
 * 包围盒、边包围盒和交点缓冲只在验证阶段有效。
 *
 * prefix 允许上层先把一段内存留给别的用途（例如 TIGER 预处理）。
 */
pf_status pf_validation_layout_init(
    pf_validation_workspace *layout, void *memory, size_t capacity,
    size_t polygon_count, size_t vertices, size_t prefix,
    size_t *retained_end, size_t *validation_end)
{
    size_t offset = prefix;
    void *address;
    const pf_status reserve_failure = memory == NULL ? PF_STATUS_SIZE_OVERFLOW :
                                                       PF_STATUS_INSUFFICIENT_WORKSPACE;

    if (vertices > SIZE_MAX - 2u || vertices > SIZE_MAX / sizeof(pf_bounding_box) ||
        vertices + 2u > SIZE_MAX / sizeof(pf_point) ||
        polygon_count > SIZE_MAX / sizeof(pf_bounding_box) ||
        polygon_count > SIZE_MAX / sizeof(pf_polygon_index) || polygon_count > SIZE_MAX / sizeof(size_t))
    {
        return PF_STATUS_SIZE_OVERFLOW;
    }
    if (memory != NULL && (uintptr_t)memory % _Alignof(pf_validation_alignment_types) != 0u)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    if (memory != NULL && prefix > capacity)
    {
        return PF_STATUS_INSUFFICIENT_WORKSPACE;
    }

    if (!pf_reserve_workspace_array(memory, capacity, &offset, polygon_count,
                                    sizeof(size_t), _Alignof(size_t), &address))
    {
        return reserve_failure;
    }
    layout->parents = address;
    *retained_end = offset;
    if (!pf_reserve_workspace_array(memory, capacity, &offset, polygon_count,
                                    sizeof(pf_polygon_index), _Alignof(pf_polygon_index), &address))
    {
        return reserve_failure;
    }
    layout->ids = address;
    if (!pf_reserve_workspace_array(memory, capacity, &offset, polygon_count,
                                    sizeof(pf_bounding_box), _Alignof(pf_bounding_box), &address))
    {
        return reserve_failure;
    }
    layout->boxes = address;

    /* Single-ring edge boxes expire before the pair classifier uses cut points. */
    size_t edges_end = offset;
    if (!pf_reserve_workspace_array(memory, capacity, &edges_end, vertices,
                                    sizeof(pf_bounding_box), _Alignof(pf_bounding_box), &address))
    {
        return reserve_failure;
    }
    layout->edges = address;
    if (!pf_reserve_workspace_array(memory, capacity, &offset, vertices + 2u,
                                    sizeof(pf_point), _Alignof(pf_point), &address))
    {
        return reserve_failure;
    }
    layout->cuts = address;
    *validation_end = edges_end > offset ? edges_end : offset;
#if POLYGON_FILL_ENABLE_COST_STATS
    layout->stats = NULL;
#endif
    return PF_STATUS_OK;
}

/* 查询验证阶段所需工作区；大小按 P/E 计算，不读取顶点数据。 */
pf_status pf_validation_workspace_size(
    size_t polygon_count, size_t vertices, size_t *size_bytes, size_t *alignment)
{
    pf_validation_workspace layout;
    size_t kept, required;
    if (size_bytes == NULL || alignment == NULL || size_bytes == alignment)
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    const pf_status status = pf_validation_layout_init(&layout, NULL, 0,
        polygon_count, vertices, sizeof(pf_validated_geometry), &kept, &required);
    if (status == PF_STATUS_OK)
    {
        *size_bytes = required;
        *alignment = _Alignof(pf_validation_alignment_types);
    }
    return status;
}

/* 已验证上下文保留区的字节数，供重叠检查与生命周期管理使用。 */
size_t pf_validated_geometry_storage_size(const pf_validated_geometry *validated)
{
    return pf_context_is_valid(validated) ? validated->retained_bytes : 0u;
}

/*
 * 公共验证入口：按 P/E 和栅格高度切分工作区后调用布局版本。
 * 成功后上下文中的父索引可被两种算法直接复用。
 */
pf_status pf_validate_geometry(
    const pf_polygon *polygons, size_t polygon_count, size_t width, size_t height,
    void *memory, size_t capacity, const pf_validated_geometry **validated, pf_error *error)
{
    const pf_memory_range slot = {validated, sizeof(*validated)};
    const pf_memory_range work = {memory, capacity};
    const pf_memory_range diagnostic = {error, sizeof(*error)};
    pf_validation_workspace layout;
    size_t vertices, kept, required;
    pf_status status;

    if (pf_ranges_overlap(slot, diagnostic))
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    if (pf_ranges_overlap(work, diagnostic) ||
        pf_input_overlaps(polygons, polygon_count, &diagnostic, 1))
    {
        error = NULL;
    }
    if (validated == NULL || pf_ranges_overlap(work, slot) ||
        pf_input_overlaps(polygons, polygon_count, &slot, 1))
    {
        return pf_api_status(PF_STATUS_INVALID_ARGUMENT, error);
    }
    *validated = NULL;
    if ((error == NULL && diagnostic.base != NULL) ||
        pf_input_overlaps(polygons, polygon_count, &work, 1))
    {
        return pf_api_status(PF_STATUS_INVALID_ARGUMENT, error);
    }
    status = pf_count_vertices(polygons, polygon_count, &vertices);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    if (memory == NULL)
    {
        return pf_api_status(PF_STATUS_INSUFFICIENT_WORKSPACE, error);
    }
    status = pf_validation_layout_init(&layout, memory, capacity, polygon_count, vertices,
                                       sizeof(pf_validated_geometry), &kept, &required);
    if (status != PF_STATUS_OK)
    {
        return pf_api_status(status, error);
    }
    pf_validated_geometry *context = memory;
    *context = (pf_validated_geometry){0};
    status = pf_validate_geometry_layout(polygons, polygon_count, width, height, &layout, error);
    if (status != PF_STATUS_OK)
    {
        return status;
    }
    *context = (pf_validated_geometry){context, polygons, layout.parents, polygon_count, vertices,
                                      width, height, kept};
    *validated = context;
    return PF_STATUS_OK;
}
