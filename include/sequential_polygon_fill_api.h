#ifndef SEQUENTIAL_POLYGON_FILL_API_H
#define SEQUENTIAL_POLYGON_FILL_API_H

#include "geometry_validation.h"

#ifdef __cplusplus
extern "C" {
#endif

/** Complete-call workspace for validation and sequential rasterization. */
pf_status spf_workspace_size(
    size_t polygon_count, size_t total_vertex_count, size_t image_height,
    size_t *size_bytes, size_t *alignment);

pf_status spf_validate(
    const pf_polygon *polygons, size_t polygon_count, size_t width, size_t height,
    void *workspace, size_t workspace_size, pf_error *error);

pf_status spf_rasterize(
    const pf_polygon *polygons, size_t polygon_count, pf_raster *raster,
    void *workspace, size_t workspace_size, pf_error *error);

/** Query just the writable scan arrays for an existing validated context. */
pf_status spf_scan_workspace_size(
    const pf_validated_geometry *validated, size_t *size_bytes, size_t *alignment);

/**
 * Scan a read-only context with matching raster dimensions. Each call has its
 * own naturally aligned writable workspace, raster and optional error object.
 * The input, retained context, workspace and raster storage are disjoint.
 * Geometry and float environment follow the common binary64 contract.
 * Any failure leaves the raster untouched.
 */
pf_status spf_rasterize_validated(
    const pf_validated_geometry *validated, pf_raster *raster,
    void *workspace, size_t workspace_size, pf_error *error);

#ifdef __cplusplus
}
#endif

#endif
