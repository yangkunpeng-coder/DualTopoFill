#ifndef PF_GEOMETRY_VALIDATION_H
#define PF_GEOMETRY_VALIDATION_H

#include "polygon_fill_types.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct pf_validated_geometry pf_validated_geometry;

/** Size and natural alignment for the retained context and temporary validation arrays. */
pf_status pf_validation_workspace_size(
    size_t polygon_count,
    size_t total_vertex_count,
    size_t *size_bytes,
    size_t *alignment);

/**
 * Validate geometry and bind it to width and height. A valid result slot is set
 * to NULL on failure. The case may be empty. The caller owns the storage and
 * keeps the polygon descriptors and points unchanged until all uses finish.
 * Input, workspace, result slot and optional error must be disjoint.
 * Workspace must have no declared effective type (for example, malloc storage).
 */
pf_status pf_validate_geometry(
    const pf_polygon *polygons,
    size_t polygon_count,
    size_t width,
    size_t height,
    void *workspace,
    size_t workspace_size,
    const pf_validated_geometry **validated,
    pf_error *error);

/**
 * Size of the read-only prefix retained in the validation workspace. After
 * validation, the remaining bytes may be reused as aligned scan scratch.
 * Returns zero for a NULL context. End all scans before reusing the prefix.
 */
size_t pf_validated_geometry_storage_size(const pf_validated_geometry *validated);

#ifdef __cplusplus
}
#endif

#endif
