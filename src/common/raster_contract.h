#ifndef PF_RASTER_CONTRACT_H
#define PF_RASTER_CONTRACT_H

#include "geometry_validation_internal.h"

pf_status pf_check_raster(const pf_raster *raster, size_t *pixel_bytes);

pf_status pf_check_validated_raster(
    const pf_validated_geometry *validated, const pf_raster *raster,
    void *workspace, size_t workspace_size, pf_error *error);

#endif
