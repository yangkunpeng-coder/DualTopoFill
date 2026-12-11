#include "dualtopofill.h"
#include "sequential_polygon_fill_api.h"

#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(condition) do { \
    if (!(condition)) { fprintf(stderr, "line %d: %s\n", __LINE__, #condition); return 1; } \
} while (0)

enum { WIDTH = 8, HEIGHT = 6, STRIDE = 11, PIXELS = HEIGHT * STRIDE };
static const uint32_t sentinel = UINT32_C(0xa5a5a5a5);

static bool correct_pixels(const uint32_t *pixels, uint32_t root_class)
{
    for (size_t y = 0; y < HEIGHT; ++y)
    {
        for (size_t x = 0; x < STRIDE; ++x)
        {
            const bool in_hole = x >= 2 && x < 6 && y >= 1 && y < 5;
            const bool in_island = x >= 3 && x < 5 && y >= 2 && y < 4;
            const uint32_t expected = x >= WIDTH ? sentinel : in_island ? 9u : in_hole ? 0u : root_class;
            if (pixels[y * STRIDE + x] != expected)
            {
                return false;
            }
        }
    }
    return true;
}

int main(void)
{
    pf_point root_points[32] = {{0, 0}, {8, 0}, {8, 6}, {0, 6}};
    const pf_point hole_points[] = {{2, 1}, {6, 1}, {6, 5}, {2, 5}};
    const pf_point island_points[] = {{3, 2}, {5, 2}, {5, 4}, {3, 4}};
    pf_polygon polygons[] = {
        {3, 2, PF_OPERATION_PAINT, 9, island_points, 4},
        {1, PF_NO_PARENT, PF_OPERATION_PAINT, 5, root_points, 4},
        {2, 1, PF_OPERATION_HOLE, 0, hole_points, 4}
    };
    uint32_t baseline_pixels[PIXELS], before[PIXELS];
    _Alignas(pf_error) uint32_t dual_pixels[PIXELS];
    pf_raster baseline = {baseline_pixels, WIDTH, HEIGHT, STRIDE, 0};
    pf_raster dual = {dual_pixels, WIDTH, HEIGHT, STRIDE, 0};
    pf_error error;
    const pf_validated_geometry *context = NULL;
    size_t validation_bytes, validation_alignment, legacy_spf, legacy_dtf, alignment;

    CHECK(pf_validation_workspace_size(3, 12, &validation_bytes, &validation_alignment) == PF_STATUS_OK);
    CHECK(pf_validation_workspace_size(SIZE_MAX, 12, &legacy_spf, &alignment) == PF_STATUS_SIZE_OVERFLOW);
    CHECK(pf_validation_workspace_size(3, SIZE_MAX, &legacy_spf, &alignment) == PF_STATUS_SIZE_OVERFLOW);
    CHECK(pf_validation_workspace_size(3, 12, &alignment, &alignment) == PF_STATUS_INVALID_ARGUMENT);
    CHECK(spf_workspace_size(3, 12, HEIGHT, &legacy_spf, &alignment) == PF_STATUS_OK);
    CHECK(dtf_workspace_size(3, 12, HEIGHT, &legacy_dtf, &alignment) == PF_STATUS_OK);

    unsigned char *validation_memory = malloc(validation_bytes + legacy_spf + validation_alignment);
    unsigned char *snapshot = malloc(validation_bytes);
    void *legacy_baseline_memory = malloc(legacy_spf);
    void *legacy_dual_memory = malloc(legacy_dtf);
    CHECK(validation_memory && snapshot && legacy_baseline_memory && legacy_dual_memory);
    CHECK((uintptr_t)validation_memory % validation_alignment == 0);
    memset(validation_memory, 0xa5, validation_bytes);
    CHECK(pf_validate_geometry(polygons, 3, WIDTH, HEIGHT, validation_memory, validation_bytes - 1,
                               &context, &error) == PF_STATUS_INSUFFICIENT_WORKSPACE);
    CHECK(context == NULL && error.code == PF_ERROR_INSUFFICIENT_WORKSPACE);
    CHECK(pf_validate_geometry(polygons, 3, WIDTH, HEIGHT, validation_memory + 1, validation_bytes,
                               &context, &error) == PF_STATUS_INVALID_ARGUMENT);
    CHECK(context == NULL);
    CHECK(pf_validate_geometry(polygons, 3, WIDTH, HEIGHT, root_points, sizeof(root_points),
                               &context, &error) == PF_STATUS_INVALID_ARGUMENT);
    CHECK(context == NULL && root_points[0].x == 0 && root_points[2].y == 6);
    CHECK(pf_validate_geometry(polygons, 3, WIDTH, HEIGHT, validation_memory, validation_bytes,
                               &context, &error) == PF_STATUS_OK);
    CHECK(context != NULL && error.code == PF_ERROR_NONE);
    const size_t kept = pf_validated_geometry_storage_size(context);
    CHECK(kept > 3 * sizeof(size_t) && kept < validation_bytes);
    memcpy(snapshot, validation_memory, validation_bytes);

    size_t spf_bytes, spf_alignment, dtf_bytes, dtf_alignment;
    CHECK(spf_scan_workspace_size(context, &spf_bytes, &spf_alignment) == PF_STATUS_OK);
    CHECK(dtf_scan_workspace_size(context, &dtf_bytes, &dtf_alignment) == PF_STATUS_OK);
    CHECK(spf_bytes < legacy_spf && dtf_bytes < legacy_dtf);
    unsigned char *spf_memory = malloc(spf_bytes + spf_alignment);
    unsigned char *dtf_memory = malloc(dtf_bytes + dtf_alignment);
    CHECK(spf_memory && dtf_memory);
    memset(before, 0xa5, sizeof(before));
    memcpy(baseline_pixels, before, sizeof(before));
    memcpy(dual_pixels, before, sizeof(before));
    CHECK(spf_rasterize(polygons, 3, &baseline, legacy_baseline_memory, legacy_spf, &error) == PF_STATUS_OK);
    CHECK(dtf_rasterize(polygons, 3, &dual, legacy_dual_memory, legacy_dtf, &error) == PF_STATUS_OK);
    CHECK(correct_pixels(baseline_pixels, 5) && memcmp(baseline_pixels, dual_pixels, sizeof(before)) == 0);
    for (size_t repeat = 0; repeat < 3; ++repeat)
    {
        memcpy(baseline_pixels, before, sizeof(before));
        memcpy(dual_pixels, before, sizeof(before));
        CHECK(spf_rasterize_validated(context, &baseline, spf_memory, spf_bytes, &error) == PF_STATUS_OK);
        CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes, &error) == PF_STATUS_OK);
        CHECK(correct_pixels(dual_pixels, 5) && memcmp(baseline_pixels, dual_pixels, sizeof(before)) == 0);
        CHECK(memcmp(validation_memory, snapshot, validation_bytes) == 0);
    }

    memcpy(dual_pixels, before, sizeof(before));
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes - 1, &error) == PF_STATUS_INSUFFICIENT_WORKSPACE);
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory + 1, dtf_bytes, &error) == PF_STATUS_INVALID_ARGUMENT);
    CHECK(dtf_rasterize_validated(context, &dual, NULL, 0, &error) == PF_STATUS_INSUFFICIENT_WORKSPACE);
    CHECK(dtf_rasterize_validated(context, &dual, validation_memory, validation_bytes, &error) == PF_STATUS_INVALID_ARGUMENT);
    CHECK(dtf_rasterize_validated(context, &dual, dual_pixels, sizeof(dual_pixels), &error) == PF_STATUS_INVALID_ARGUMENT);
    CHECK(dtf_rasterize_validated(context, &dual, root_points, sizeof(root_points), &error) == PF_STATUS_INVALID_ARGUMENT);
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes,
                                 (pf_error *)dual_pixels) == PF_STATUS_INVALID_ARGUMENT);
    dual.width = WIDTH - 1;
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes, &error) == PF_STATUS_INVALID_RASTER);
    dual.width = WIDTH;
    dual.height = HEIGHT - 1;
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes, &error) == PF_STATUS_INVALID_RASTER);
    dual.height = SIZE_MAX;
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes, &error) == PF_STATUS_SIZE_OVERFLOW);
    dual.height = HEIGHT;
    CHECK(memcmp(dual_pixels, before, sizeof(before)) == 0);
    CHECK(memcmp(validation_memory, snapshot, validation_bytes) == 0);

    uint32_t *original_pixels = dual.pixels;
    dual.pixels = (uint32_t *)root_points;
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes, &error) == PF_STATUS_INVALID_ARGUMENT);
    dual.pixels = (uint32_t *)validation_memory;
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes, &error) == PF_STATUS_INVALID_ARGUMENT);
    dual.pixels = original_pixels;
    CHECK(memcmp(validation_memory, snapshot, validation_bytes) == 0);

    const size_t offset = kept + (spf_alignment - kept % spf_alignment) % spf_alignment;
    CHECK(spf_rasterize_validated(context, &baseline, validation_memory + offset, spf_bytes, &error) == PF_STATUS_OK);
    CHECK(memcmp(validation_memory, snapshot, kept) == 0);
    CHECK(correct_pixels(baseline_pixels, 5));

    const pf_validated_geometry *prior = context;
    polygons[1].class_id = 0;
    CHECK(pf_validate_geometry(polygons, 3, WIDTH, HEIGHT, validation_memory, validation_bytes,
                               &context, &error) == PF_STATUS_INVALID_GEOMETRY);
    CHECK(context == NULL && error.code == PF_ERROR_INVALID_CLASS_ID);
    CHECK(pf_validated_geometry_storage_size(prior) == 0);
    CHECK(dtf_rasterize_validated(prior, &dual, dtf_memory, dtf_bytes, &error) == PF_STATUS_INVALID_ARGUMENT);
    CHECK(memcmp(dual_pixels, before, sizeof(before)) == 0);

    polygons[1].class_id = 11;
    CHECK(pf_validate_geometry(polygons, 3, WIDTH, HEIGHT, validation_memory, validation_bytes,
                               &context, &error) == PF_STATUS_OK);
    CHECK(spf_rasterize_validated(context, &baseline, spf_memory, spf_bytes, NULL) == PF_STATUS_OK);
    CHECK(dtf_rasterize_validated(context, &dual, dtf_memory, dtf_bytes, NULL) == PF_STATUS_OK);
    CHECK(correct_pixels(baseline_pixels, 11) && memcmp(baseline_pixels, dual_pixels, sizeof(before)) == 0);

    CHECK(pf_validate_geometry(NULL, 0, WIDTH, HEIGHT, validation_memory, validation_bytes,
                               &context, &error) == PF_STATUS_OK);
    CHECK(dtf_scan_workspace_size(context, &dtf_bytes, &dtf_alignment) == PF_STATUS_OK && dtf_bytes == 0);
    memcpy(dual_pixels, before, sizeof(before));
    CHECK(dtf_rasterize_validated(context, &dual, NULL, 0, &error) == PF_STATUS_OK);
    for (size_t y = 0; y < HEIGHT; ++y)
    {
        for (size_t x = 0; x < STRIDE; ++x)
        {
            CHECK(dual_pixels[y * STRIDE + x] == (x < WIDTH ? 0u : sentinel));
        }
    }
    free(dtf_memory);
    free(spf_memory);
    free(legacy_dual_memory);
    free(legacy_baseline_memory);
    free(snapshot);
    free(validation_memory);
    return 0;
}
