/*
 * raster_contract.c — 输出栅格的内存契约检查
 *
 * 两个入口分别是：检查 raster 描述符本身是否合法（pf_check_raster），
 * 以及检查"已验证上下文 + 输出 + 工作区 + error"四块内存是否互不重叠
 * （pf_check_validated_raster）。重叠检查必须在内核写入之前完成，
 * 这样任何失败都不会破坏调用者的缓冲区。
 */

#include "raster_contract.h"
#include "workspace_common.h"

/*
 * 校验栅格描述符并计算逻辑像素占用的字节数。
 *
 * 拒绝条件：空指针、宽高为 0、stride 小于宽、背景值非 0（v0.1 只支持 0）。
 * storage_count 按"最后一行只算 width 个像素"计算，行尾 padding 不属于
 * 契约范围，内核也不会写它。
 */
pf_status pf_check_raster(const pf_raster *raster, size_t *pixel_bytes)
{
    *pixel_bytes = 0;
    if (raster == NULL || raster->pixels == NULL || raster->width == 0 ||
        raster->height == 0 || raster->stride_pixels < raster->width ||
        raster->background_value != 0)
    {
        return PF_STATUS_INVALID_RASTER;
    }
    if (raster->height > SIZE_MAX / raster->width ||
        raster->height - 1u > (SIZE_MAX - raster->width) / raster->stride_pixels)
    {
        return PF_STATUS_SIZE_OVERFLOW;
    }
    const size_t storage_count = (raster->height - 1u) * raster->stride_pixels + raster->width;
    if (storage_count > SIZE_MAX / sizeof(*raster->pixels))
    {
        return PF_STATUS_SIZE_OVERFLOW;
    }
    *pixel_bytes = storage_count * sizeof(*raster->pixels);
    return PF_STATUS_OK;
}

/*
 * 已验证栅格化的完整前置换检查。
 *
 * 顺序有讲究：先查 error 与其余各块是否重叠（error 可能被写入），
 * 再判上下文有效性，然后才检查栅格描述符与尺寸一致性。
 * 后置：任何返回非 OK 的情形下，输出缓冲区和 error 之外的内存均未被修改。
 */
pf_status pf_check_validated_raster(
    const pf_validated_geometry *validated, const pf_raster *raster,
    void *workspace, size_t workspace_size, pf_error *error)
{
    size_t pixel_bytes;
    const pf_status raster_status = pf_check_raster(raster, &pixel_bytes);
    const bool valid_context = pf_context_is_valid(validated);
    const pf_memory_range context = {validated, valid_context ? validated->retained_bytes : 0u};
    const pf_memory_range descriptor = {raster, sizeof(*raster)};
    const pf_memory_range pixels = {pixel_bytes != 0 ? raster->pixels : NULL, pixel_bytes};
    const pf_memory_range scratch = {workspace, workspace_size};
    const pf_memory_range diagnostic = {error, sizeof(*error)};

    if (pf_ranges_overlap(diagnostic, context) || pf_ranges_overlap(diagnostic, descriptor) ||
        pf_ranges_overlap(diagnostic, pixels) || pf_ranges_overlap(diagnostic, scratch) ||
        (valid_context && pf_input_overlaps(validated->polygons, validated->polygon_count, &diagnostic, 1)))
    {
        return PF_STATUS_INVALID_ARGUMENT;
    }
    if (!valid_context)
    {
        return pf_api_status(PF_STATUS_INVALID_ARGUMENT, error);
    }
    if (raster_status != PF_STATUS_OK)
    {
        return pf_api_status(raster_status, error);
    }
    if (raster->width != validated->width || raster->height != validated->height)
    {
        return pf_api_status(PF_STATUS_INVALID_RASTER, error);
    }
    const pf_memory_range write_ranges[] = {pixels, scratch};
    if (pf_ranges_overlap(context, pixels) || pf_ranges_overlap(context, scratch) ||
        pf_ranges_overlap(descriptor, pixels) || pf_ranges_overlap(descriptor, scratch) ||
        pf_ranges_overlap(pixels, scratch) ||
        pf_input_overlaps(validated->polygons, validated->polygon_count, write_ranges, 2))
    {
        return pf_api_status(PF_STATUS_INVALID_ARGUMENT, error);
    }
    return PF_STATUS_OK;
}
