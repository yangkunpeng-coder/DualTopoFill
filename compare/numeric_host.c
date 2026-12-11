/* Test only: exercise the same exact crossing primitive as DTF without a raster. */
#include "cost_stats.h"
#include "scan_primitives.h"

size_t dtf_test_crossing_key(double ax, double ay, double bx, double by,
                             double y, size_t width, int *on_center)
{
    const pf_scan_edge edge = {{ax, ay}, {bx, by}, 0, 0, 0};
    bool hit;
    const size_t q = pf_crossing_key(&edge, width, y, &hit, NULL);
    *on_center = hit ? 1 : 0;
    return q;
}
