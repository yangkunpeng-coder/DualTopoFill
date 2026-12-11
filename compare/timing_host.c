/* Benchmark DLL only. Link against the same uninstrumented public scan used
 * by callers. The native timer avoids including FFI and Python dispatch. */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif

#include "benchmark_adapter.h"
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <time.h>
#endif

int algorithm_bench_clock_frequency(uint64_t *frequency)
{
#ifdef _WIN32
    LARGE_INTEGER value;
    if (!QueryPerformanceFrequency(&value) || value.QuadPart <= 0)
    {
        return -1;
    }
    *frequency = (uint64_t)value.QuadPart;
#else
    *frequency = UINT64_C(1000000000);
#endif
    return 0;
}

static bool clock_ticks(uint64_t *ticks)
{
#ifdef _WIN32
    LARGE_INTEGER value;
    if (!QueryPerformanceCounter(&value) || value.QuadPart < 0)
    {
        return false;
    }
    *ticks = (uint64_t)value.QuadPart;
#else
    struct timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value) != 0)
    {
        return false;
    }
    *ticks = (uint64_t)value.tv_sec * UINT64_C(1000000000) + (uint64_t)value.tv_nsec;
#endif
    return true;
}

int algorithm_bench_scan_timed(
    const pf_validated_geometry *validated, pf_raster *raster,
    void *workspace, size_t capacity, pf_error *error, uint64_t *elapsed_ticks)
{
    uint64_t start, end;
    if (elapsed_ticks == NULL || !clock_ticks(&start))
    {
        return -1;
    }
    const pf_status status = benchmark_rasterize_validated(validated, raster, workspace, capacity, error);
    if (!clock_ticks(&end) || end < start)
    {
        return -1;
    }
    *elapsed_ticks = end - start;
    return (int)status;
}
