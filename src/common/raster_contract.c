#include "raster_contract.h"
#include "workspace_common.h"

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
