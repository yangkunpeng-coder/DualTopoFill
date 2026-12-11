/* 宿主实验适配：分配在计时之外，验证与扫描可分别计时，也可完整组合。 */
#include "benchmark_adapter.h"

#include <stdlib.h>

#if POLYGON_FILL_ENABLE_COST_STATS
#include "instrumented_scan.h"

int algorithm_bench_count_validated(
    const pf_validated_geometry *validated, pf_raster *raster, pf_cost_stats *stats)
{
    benchmark_workspace_layout layout;
    void *memory = NULL;
    const pf_status status = instrumented_scan_layout(validated, raster, &layout, &memory);
    if (status == PF_STATUS_OK)
    {
        *stats = (pf_cost_stats){0};
        layout.scan.stats = stats;
        pf_span_writer writer = {.raster = raster};
        benchmark_scan_execute(validated->polygons, validated->polygon_count, &writer, &layout.scan);
    }
    free(memory);
    return (int)status;
}
#endif

typedef struct benchmark_context
{
    const pf_polygon *polygons;
    size_t polygon_count;
    pf_raster raster;
    benchmark_workspace_layout layout;
    void *workspace_memory;
    bool validated;
    pf_cost_stats validation_stats;
    pf_cost_stats scan_stats;
} benchmark_context;

/* 输入与像素由宿主调用者持有，直到销毁 context；工作区由本适配器分配。 */
benchmark_context *algorithm_bench_create(const pf_polygon *polygons, size_t polygon_count, const pf_raster *raster)
{
    size_t total_vertex_count;
    size_t workspace_size;
    size_t workspace_alignment;
    if (raster == NULL || raster->pixels == NULL || raster->width == 0 || raster->height == 0 ||
        raster->stride_pixels < raster->width || raster->background_value != 0 ||
        raster->height - 1u > (SIZE_MAX - raster->width) / raster->stride_pixels ||
        (raster->height - 1u) * raster->stride_pixels + raster->width > SIZE_MAX / sizeof(uint32_t))
    {
        return NULL;
    }
    if (pf_count_vertices(polygons, polygon_count, &total_vertex_count) != PF_STATUS_OK ||
        benchmark_workspace_size(polygon_count, total_vertex_count, raster->height,
                           &workspace_size, &workspace_alignment) != PF_STATUS_OK)
    {
        return NULL;
    }
    benchmark_context *context = malloc(sizeof(*context));
    if (context == NULL)
    {
        return NULL;
    }
    context->workspace_memory = malloc(workspace_size);
    if (context->workspace_memory == NULL ||
        benchmark_workspace_layout_init(&context->layout, context->workspace_memory, workspace_size,
                                  polygon_count, total_vertex_count, raster->height) != PF_STATUS_OK)
    {
        free(context->workspace_memory);
        free(context);
        return NULL;
    }
    context->polygons = polygons;
    context->polygon_count = polygon_count;
    context->raster = *raster;
    context->validated = false;
    context->validation_stats = (pf_cost_stats){0};
    context->scan_stats = (pf_cost_stats){0};
#if POLYGON_FILL_ENABLE_COST_STATS
    context->layout.validation.stats = &context->validation_stats;
    context->layout.scan.stats = &context->scan_stats;
#endif
    return context;
}

void algorithm_bench_destroy(benchmark_context *context)
{
    if (context != NULL)
    {
        free(context->workspace_memory);
        free(context);
    }
}

int algorithm_bench_validate(benchmark_context *context)
{
#if POLYGON_FILL_ENABLE_COST_STATS
    context->validation_stats = (pf_cost_stats){0};
#endif
    const pf_status status = benchmark_validate_internal(context->polygons, context->polygon_count,
                                    context->raster.width, context->raster.height, &context->layout.validation, NULL);
    context->validated = status == PF_STATUS_OK;
    return (int)status;
}

/* 单一算法宿主；仅允许验证成功后的扫描。 */
int algorithm_bench_scan(benchmark_context *context)
{
    if (!context->validated)
    {
        return -1;
    }
#if POLYGON_FILL_ENABLE_COST_STATS
    context->scan_stats = (pf_cost_stats){0};
#endif
    pf_span_writer writer;
    writer.raster = &context->raster;
    benchmark_scan_execute(context->polygons, context->polygon_count, &writer, &context->layout.scan);
    return 0;
}

int algorithm_bench_end_to_end(benchmark_context *context)
{
    const int status = algorithm_bench_validate(context);
    return status == 0 ? algorithm_bench_scan(context) : status;
}

size_t algorithm_bench_workspace_bytes(const benchmark_context *context)
{
    return context->layout.required_bytes;
}

/* 两个输出对象均由调用者持有且非空；只供统计构建使用。 */
void algorithm_bench_get_stats(const benchmark_context *context, pf_cost_stats *validation, pf_cost_stats *scan)
{
    *validation = context->validation_stats;
    *scan = context->scan_stats;
}

/* Experiment-only scan-array footprint, using this toolchain's actual sizeof.
 * Shared parent indices are included; validation-only arrays, alignment padding,
 * allocator/context overhead, input and raster output are excluded. This is not
 * process RSS and does not change the public API or workspace layout. */
size_t algorithm_bench_scan_array_bytes(size_t p, size_t v, size_t h)
{
    size_t bytes;
    size_t alignment;
    if (benchmark_workspace_size(p, v, h, &bytes, &alignment) != PF_STATUS_OK)
    {
        return SIZE_MAX;
    }
#if defined(DTF_BENCHMARK_ADAPTER_H)
    return p * (sizeof(size_t) + sizeof(pf_scan_state)) +
           v * (sizeof(pf_scan_edge) + sizeof(dtf_edge_cache) + 4u * sizeof(dtf_event) + 2u * sizeof(size_t)) +
           (dtf_dense_schedule(h, v) ? h * sizeof(size_t) : 0u);
#else
    return p * (3u * sizeof(size_t) + sizeof(pf_scan_state)) +
           v * (sizeof(pf_scan_edge) + 3u * sizeof(pf_scan_event)) + h * sizeof(size_t);
#endif
}
