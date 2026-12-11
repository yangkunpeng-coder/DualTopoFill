#include "benchmark_adapter.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int algorithm_bench_clock_frequency(uint64_t *frequency);
int algorithm_bench_scan_timed(
    const pf_validated_geometry *validated, pf_raster *raster, void *workspace,
    size_t capacity, pf_error *error, uint64_t *elapsed_ticks);

#define CHECK(condition) do { \
    if (!(condition)) { fprintf(stderr, "line %d: %s\n", __LINE__, #condition); return 1; } \
} while (0)

int main(void)
{
    const pf_point points[] = {{0, 0}, {2, 0}, {2, 2}, {0, 2}};
    const pf_polygon polygon = {1, PF_NO_PARENT, PF_OPERATION_PAINT, 7, points, 4};
    const pf_validated_geometry *context = NULL;
    size_t validation_bytes, validation_alignment, scan_bytes, scan_alignment;
    uint64_t frequency, duration = UINT64_MAX;
    uint32_t pixels[14], reference[14], expected[14];
    memset(expected, 0xa5, sizeof(expected));
    expected[1] = expected[2] = expected[7] = expected[8] = 7;
    expected[3] = expected[4] = expected[9] = expected[10] = 0;
    pf_raster output = {pixels + 1, 4, 2, 6, 0};
    pf_raster untimed = {reference + 1, 4, 2, 6, 0};
    pf_error error;

    CHECK(algorithm_bench_clock_frequency(&frequency) == 0 && frequency > 0);
    CHECK(pf_validation_workspace_size(1, 4, &validation_bytes, &validation_alignment) == PF_STATUS_OK);
    void *validation = malloc(validation_bytes);
    CHECK(validation && (uintptr_t)validation % validation_alignment == 0);
    CHECK(pf_validate_geometry(&polygon, 1, 4, 2, validation, validation_bytes, &context, &error) == PF_STATUS_OK);
    CHECK(benchmark_scan_workspace_size(context, &scan_bytes, &scan_alignment) == PF_STATUS_OK);
    void *workspace = malloc(scan_bytes);
    CHECK(workspace && (uintptr_t)workspace % scan_alignment == 0);
    memset(pixels, 0xa5, sizeof(pixels));
    memset(reference, 0xa5, sizeof(reference));
    CHECK(benchmark_rasterize_validated(context, &untimed, workspace, scan_bytes, &error) == PF_STATUS_OK);
    for (size_t repeat = 0; repeat < 3; ++repeat)
    {
        CHECK(algorithm_bench_scan_timed(context, &output, workspace, scan_bytes, &error, &duration) == PF_STATUS_OK);
        CHECK(duration != UINT64_MAX && error.code == PF_ERROR_NONE);
        CHECK(memcmp(pixels, expected, sizeof(pixels)) == 0 && memcmp(pixels, reference, sizeof(pixels)) == 0);
        pixels[1] = 0;
    }
    memcpy(pixels, reference, sizeof(pixels));
    output.width -= 1;
    CHECK(algorithm_bench_scan_timed(context, &output, workspace, scan_bytes, &error, &duration) ==
          PF_STATUS_INVALID_RASTER);
    CHECK(memcmp(pixels, reference, sizeof(pixels)) == 0);
    free(workspace);
    free(validation);
    return 0;
}
