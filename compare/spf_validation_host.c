/* Validation-only experiment adapter. No raster allocation or scan. */
#include "benchmark_adapter.h"
#include <stdlib.h>

int algorithm_test_validate(const pf_polygon *polygons, size_t polygon_count,
                            size_t width, size_t height, pf_error *error)
{
    size_t vertices, bytes, alignment;
    pf_status status = pf_count_vertices(polygons, polygon_count, &vertices);
    if (status != PF_STATUS_OK) return (int)status;
    status = benchmark_workspace_size(polygon_count, vertices, height, &bytes, &alignment);
    if (status != PF_STATUS_OK) return (int)status;
    void *memory = malloc(bytes);
    if (memory == NULL) return (int)PF_STATUS_OUT_OF_MEMORY;
    benchmark_workspace_layout layout;
    status = benchmark_workspace_layout_init(&layout, memory, bytes, polygon_count, vertices, height);
    if (status == PF_STATUS_OK)
        status = benchmark_validate_internal(polygons, polygon_count, width, height, &layout.validation, error);
    free(memory);
    return (int)status;
}
