#ifndef PF_RASTER_CONTRACT_H
#define PF_RASTER_CONTRACT_H

/*
 * raster_contract.h — 输出栅格契约检查的声明
 *
 * 内核写入前必须调用这两个函数，确认栅格描述符合法且各内存区互不重叠；
 * 实现见 raster_contract.c。
 */

#include "geometry_validation_internal.h"

pf_status pf_check_raster(const pf_raster *raster, size_t *pixel_bytes);

/* 检查上下文、输出、工作区与 error 四块内存互不重叠，并校验宽高一致。 */
pf_status pf_check_validated_raster(
    const pf_validated_geometry *validated, const pf_raster *raster,
    void *workspace, size_t workspace_size, pf_error *error);

#endif
