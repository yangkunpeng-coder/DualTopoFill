#ifndef DUALTOPOFILL_H
#define DUALTOPOFILL_H

#include "geometry_validation.h"

#ifdef __cplusplus
extern "C" {
#endif

#define DTF_VERSION_MAJOR 0
#define DTF_VERSION_MINOR 1
#define DTF_VERSION_PATCH 0

typedef pf_operation dtf_operation;
typedef pf_point dtf_point;
typedef pf_polygon dtf_polygon;
typedef pf_raster dtf_raster;
typedef pf_status dtf_status;
typedef pf_error_code dtf_error_code;
typedef pf_error dtf_error;

#define DTF_NO_PARENT PF_NO_PARENT
#define DTF_NO_POLYGON_ID PF_NO_POLYGON_ID
#define DTF_NO_POINT_INDEX PF_NO_POINT_INDEX
#define DTF_OPERATION_PAINT PF_OPERATION_PAINT
#define DTF_OPERATION_HOLE PF_OPERATION_HOLE
#define DTF_STATUS_OK PF_STATUS_OK
#define DTF_STATUS_INVALID_ARGUMENT PF_STATUS_INVALID_ARGUMENT
#define DTF_STATUS_INVALID_GEOMETRY PF_STATUS_INVALID_GEOMETRY
#define DTF_STATUS_INVALID_RASTER PF_STATUS_INVALID_RASTER
#define DTF_STATUS_OUT_OF_MEMORY PF_STATUS_OUT_OF_MEMORY
#define DTF_STATUS_SIZE_OVERFLOW PF_STATUS_SIZE_OVERFLOW
#define DTF_STATUS_UNSUPPORTED_NUMERIC_FORMAT PF_STATUS_UNSUPPORTED_NUMERIC_FORMAT
#define DTF_STATUS_INSUFFICIENT_WORKSPACE PF_STATUS_INSUFFICIENT_WORKSPACE
#define DTF_ERROR_NONE PF_ERROR_NONE
#define DTF_ERROR_INVALID_ARGUMENT PF_ERROR_INVALID_ARGUMENT
#define DTF_ERROR_DUPLICATE_POLYGON_ID PF_ERROR_DUPLICATE_POLYGON_ID
#define DTF_ERROR_PARENT_NOT_FOUND PF_ERROR_PARENT_NOT_FOUND
#define DTF_ERROR_PARENT_CYCLE PF_ERROR_PARENT_CYCLE
#define DTF_ERROR_ROOT_MUST_PAINT PF_ERROR_ROOT_MUST_PAINT
#define DTF_ERROR_OPERATION_NOT_ALTERNATING PF_ERROR_OPERATION_NOT_ALTERNATING
#define DTF_ERROR_TOO_FEW_POINTS PF_ERROR_TOO_FEW_POINTS
#define DTF_ERROR_NULL_POINT_ARRAY PF_ERROR_NULL_POINT_ARRAY
#define DTF_ERROR_NONFINITE_COORDINATE PF_ERROR_NONFINITE_COORDINATE
#define DTF_ERROR_COORDINATE_OUT_OF_RANGE PF_ERROR_COORDINATE_OUT_OF_RANGE
#define DTF_ERROR_DUPLICATE_CONSECUTIVE_POINT PF_ERROR_DUPLICATE_CONSECUTIVE_POINT
#define DTF_ERROR_ZERO_AREA PF_ERROR_ZERO_AREA
#define DTF_ERROR_SELF_INTERSECTION PF_ERROR_SELF_INTERSECTION
#define DTF_ERROR_CHILD_NOT_STRICTLY_CONTAINED PF_ERROR_CHILD_NOT_STRICTLY_CONTAINED
#define DTF_ERROR_UNDECLARED_NESTING PF_ERROR_UNDECLARED_NESTING
#define DTF_ERROR_INTERIOR_OVERLAP PF_ERROR_INTERIOR_OVERLAP
#define DTF_ERROR_INVALID_RASTER PF_ERROR_INVALID_RASTER
#define DTF_ERROR_STRIDE_TOO_SMALL PF_ERROR_STRIDE_TOO_SMALL
#define DTF_ERROR_SIZE_OVERFLOW PF_ERROR_SIZE_OVERFLOW
#define DTF_ERROR_OUT_OF_MEMORY PF_ERROR_OUT_OF_MEMORY
#define DTF_ERROR_NUMERIC_FORMAT_UNSUPPORTED PF_ERROR_NUMERIC_FORMAT_UNSUPPORTED
#define DTF_ERROR_INVALID_OPERATION PF_ERROR_INVALID_OPERATION
#define DTF_ERROR_INVALID_CLASS_ID PF_ERROR_INVALID_CLASS_ID
#define DTF_ERROR_DUPLICATE_GEOMETRY PF_ERROR_DUPLICATE_GEOMETRY
#define DTF_ERROR_INVALID_POLYGON_ID PF_ERROR_INVALID_POLYGON_ID
#define DTF_ERROR_INSUFFICIENT_WORKSPACE PF_ERROR_INSUFFICIENT_WORKSPACE

/**
 * 查询几何验证与栅格化共用工作区的容量和对齐要求。
 * @param polygon_count 多边形数量 P。
 * @param total_vertex_count 所有多边形 point_count 之和 E，不是最大单环顶点数。
 * @param image_height 图像高度 H，必须大于零。
 * @param size_bytes 输出所需字节数。
 * @param alignment 输出起始地址对齐值；标准 malloc 返回的内存满足所需自然对齐。
 * @return 成功返回 DTF_STATUS_OK；参数无效或尺寸溢出时返回对应状态。
 * @note 仅根据 P、E、H 计算，不读取顶点数据，不分配内存；两个输出参数不得重叠。
 *       当前工作区按不同类型建立视图，应使用无声明类型的存储（如标准 malloc 返回的内存）。
 *       仅给已声明的 unsigned char 数组加对齐，不足以满足 ISO C17 有效类型规则。
 *       工作区字节数不是固定 ABI 常量，须使用当前链接版本重新查询。
 */
dtf_status dtf_workspace_size(
    size_t polygon_count,
    size_t total_vertex_count,
    size_t image_height,
    size_t *size_bytes,
    size_t *alignment);

/**
 * 验证完整多边形集合的几何关系与父子层次。
 * @param polygons 多边形数组；polygon_count 为 0 时允许为 NULL。
 * @param polygon_count 多边形数量。
 * @param width 图像宽度，必须大于零且不超过 2^52。
 * @param height 图像高度，必须大于零且不超过 2^52。
 * @param workspace 调用者提供的工作区，起始地址满足 dtf_workspace_size 返回的对齐值。
 * @param workspace_size 工作区容量，单位为字节。
 * @param error 可选错误详情；允许为 NULL。
 * @return 验证状态；工作区不足返回 DTF_STATUS_INSUFFICIENT_WORKSPACE。
 * @note 不分配或释放内存，不修改输入；工作区不得与输入数据或 error 重叠。
 *       错误详情描述本次检测到的违规关系；多处违规时不保证报告顺序与旧实现一致。
 *       浮点契约：binary64，最近舍入，逐步下溢，每一步按 double 舍入，禁止 fast-math 和收缩。
 */
dtf_status dtf_validate(
    const dtf_polygon *polygons,
    size_t polygon_count,
    size_t width,
    size_t height,
    void *workspace,
    size_t workspace_size,
    dtf_error *error);

/**
 * 对完整多边形集合执行一次全局扫描栅格化。
 * @param polygons 多边形数组；polygon_count 为 0 时允许为 NULL。
 * @param polygon_count 多边形数量。
 * @param raster 输出标签栅格；v0.1 的 background_value 必须为 0。
 * @param workspace 调用者提供的工作区，起始地址满足 dtf_workspace_size 返回的对齐值。
 * @param workspace_size 工作区容量，单位为字节。
 * @param error 可选错误详情；允许为 NULL。
 * @return 栅格化状态；任何失败均保持输出缓冲区不变。
 * @note 核心不分配内存。工作区不得与输入、raster 描述符、error 或输出缓冲区重叠。
 *       输出不得与输入、raster 描述符或 error 重叠。浮点及存储契约同 dtf_validate。
 *       成功时每个逻辑像素恰好写入一次，行尾 padding 保持不变。
 */
dtf_status dtf_rasterize(
    const dtf_polygon *polygons,
    size_t polygon_count,
    dtf_raster *raster,
    void *workspace,
    size_t workspace_size,
    dtf_error *error);

/** 查询已验证上下文的独立扫描数组容量；所需容量为 0 时可传入空工作区。 */
dtf_status dtf_scan_workspace_size(
    const pf_validated_geometry *validated, size_t *size_bytes, size_t *alignment);

/**
 * 扫描与上下文尺寸一致的输出栅格。每次调用独立持有对齐的可写工作区、
 * 输出和可选错误对象；这些区域与输入和上下文保留区互不重叠。
 * 校验未通过时保持输出不变。浮点契约同 dtf_validate。
 */
dtf_status dtf_rasterize_validated(
    const pf_validated_geometry *validated, dtf_raster *raster,
    void *workspace, size_t workspace_size, dtf_error *error);

#ifdef __cplusplus
}
#endif

#endif
