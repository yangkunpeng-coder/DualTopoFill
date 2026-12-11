#ifndef BENCHMARK_INSTRUMENTED_SCAN_H
#define BENCHMARK_INSTRUMENTED_SCAN_H

/* Counts and write-order audit use separate builds. Bind their scan arrays
 * to the same read-only context without invoking another geometry validator. */
#include "benchmark_adapter.h"
#include "raster_contract.h"
#include <stdlib.h>

static pf_status instrumented_scan_layout(
    const pf_validated_geometry *validated, pf_raster *raster,
    benchmark_workspace_layout *layout, void **memory)
{
    size_t size, alignment, required;
    pf_status status = benchmark_scan_workspace_size(validated, &size, &alignment);
    if (status != PF_STATUS_OK)
    {
        return status;
    }
    *memory = size != 0 ? malloc(size) : NULL;
    if (size != 0 && *memory == NULL)
    {
        return PF_STATUS_OUT_OF_MEMORY;
    }
    status = pf_check_validated_raster(validated, raster, *memory, size, NULL);
    if (status == PF_STATUS_OK)
    {
        status = benchmark_scan_layout_init(&layout->scan, *memory, size, 0,
                                            validated->polygon_count, validated->total_vertex_count,
                                            validated->height, &required);
    }
    if (status == PF_STATUS_OK)
    {
        layout->scan.parent_indices = validated->parents;
    }
    return status;
}

#endif
