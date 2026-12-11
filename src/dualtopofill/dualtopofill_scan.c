#define DTF_FAST_ZERO 1
#include "dualtopofill_scan.h"
#include "scan_primitives.h"

#include <math.h>
#include <stdlib.h>
#include <float.h>
#include <fenv.h>
#include <string.h>

#define DTF_SHORT_EVENT_LIMIT 24u

static void sort_columns(dtf_scan_workspace *workspace, size_t count);

static size_t prepare_scan(const pf_polygon *polygons, size_t polygon_count, size_t image_height, dtf_scan_workspace *workspace)
{
    if (workspace->row_heads) memset(workspace->row_heads, 0xff, image_height * sizeof(size_t));
    pf_prepare_depths(polygon_count, workspace->parent_indices, workspace->states, PF_SCAN_STATS(workspace));
    for(size_t i=0;i<polygon_count;++i) workspace->states[i].boundary_count=(i+1u)^(workspace->parent_indices[i]+1u);
    size_t edge_count = 0;
    for (size_t polygon_index = 0; polygon_index < polygon_count; ++polygon_index)
    {
        edge_count = pf_prepare_polygon_edges(&polygons[polygon_index], polygon_index, edge_count, workspace->edges, workspace->row_heads, PF_SCAN_STATS(workspace));
    }
    size_t pending = PF_NO_INDEX;
    if (!workspace->row_heads && edge_count) {
        for(size_t i=0;i<edge_count;++i)
            workspace->events[i]=event_make(workspace->edges[i].next,i,0);
        sort_columns(workspace,edge_count);
        /* Within each equal-row group reverse insertion order, matching dense heads. */
        size_t group_end=edge_count;
        while(group_end) {
            size_t group_begin=group_end-1u;
            while(group_begin && workspace->events[group_begin-1u].column==workspace->events[group_end-1u].column) --group_begin;
            for(size_t j=group_begin;j<group_end;++j) {
                size_t i=event_index(workspace->events[j]);
                workspace->edges[i].next=pending; pending=i;
            }
            group_end=group_begin;
        }
    }
    const bool nearest = fegetround() == FE_TONEAREST;
    for (size_t i = 0; i < edge_count; ++i) {
        dtf_edge_cache *c = &workspace->edge_cache[i];
        const pf_scan_edge *e = &workspace->edges[i];
        c->until = 0;
        const double ax = 2.0 * e->lower_point.x, ay = 2.0 * e->lower_point.y;
        const double bx = 2.0 * e->upper_point.x, by = 2.0 * e->upper_point.y;
        c->key = 0;
        if (ax <= 2097152.0 && ay <= 2097152.0 && bx <= 2097152.0 && by <= 2097152.0 && by > ay &&
            ax == (double)(int64_t)ax && ay == (double)(int64_t)ay &&
            bx == (double)(int64_t)bx && by == (double)(int64_t)by) {
            c->ax = (int32_t)ax; c->ay = (int32_t)ay;
            c->dx = (int32_t)bx - c->ax; c->dy = (int32_t)by - c->ay;
            c->key = 1;
        } else if (nearest && e->lower_point.x != e->upper_point.x && e->upper_point.y-e->lower_point.y >= DBL_MIN) {
            c->slope = (e->upper_point.x-e->lower_point.x)/(e->upper_point.y-e->lower_point.y);
            c->key = (isfinite(c->slope) && fabs(c->slope) >= DBL_MIN) ? 2u : 0u;
        }
    }
    return pending;
}

static bool event_less(dtf_event left_event, dtf_event right_event, dtf_scan_workspace *workspace)
{
    PF_COST_ADD(workspace, sort_comparisons, 1);
    return left_event.column < right_event.column;
}

/* 仅用于固定长度短表，不允许退化为无界比较排序。 */
static void sort_short_events(dtf_event *events, size_t event_count, dtf_scan_workspace *workspace)
{
    for (size_t event_index = 1; event_index < event_count; ++event_index)
    {
        const dtf_event event = events[event_index];
        size_t slot = event_index;
        while (slot > 0 && event_less(event, events[slot - 1], workspace))
        {
            events[slot] = events[slot - 1];
            --slot;
        }
        events[slot] = event;
    }
}

/* 基数取不超过事件数的最大二次幂。每轮 O(K)，只按列分组；
 * 扫描结束后原事件数组仍用于稳定行模板。短表的比较排序具有固定上界。 */
static void sort_columns(dtf_scan_workspace *workspace, size_t count)
{
    if (count <= DTF_SHORT_EVENT_LIMIT)
    {
        sort_short_events(workspace->events, count, workspace);
        return;
    }
    size_t maximum_column = 0;
    bool is_sorted = true;
    for (size_t event_index = 0; event_index < count; ++event_index)
    {
        const size_t column = workspace->events[event_index].column;
        if (event_index != 0 && column < workspace->events[event_index - 1].column)
        {
            is_sorted = false;
        }
        if (column > maximum_column)
        {
            maximum_column = column;
        }
    }
    if (is_sorted)
    {
        return;
    }
    size_t radix = 2;
    unsigned int digit_bits = 1;
    while (radix <= count / 2 && radix <= maximum_column)
    {
        radix *= 2;
        ++digit_bits;
    }
    const size_t mask = radix - 1;
    dtf_event *source = workspace->events;
    dtf_event *target = workspace->radix_events;
    size_t remaining = maximum_column;
    unsigned int shift = 0;
    do
    {
        memset(workspace->radix_counts, 0, radix * sizeof(size_t));
        for (size_t event_index = 0; event_index < count; ++event_index)
        {
            ++workspace->radix_counts[(source[event_index].column >> shift) & mask];
        }
        size_t offset = 0;
        for (size_t bucket_index = 0; bucket_index < radix; ++bucket_index)
        {
            const size_t bucket_count = workspace->radix_counts[bucket_index];
            workspace->radix_counts[bucket_index] = offset;
            offset += bucket_count;
        }
        for (size_t event_index = 0; event_index < count; ++event_index)
        {
            const size_t bucket_index = (source[event_index].column >> shift) & mask;
            target[workspace->radix_counts[bucket_index]++] = source[event_index];
        }
        dtf_event *swap = source;
        source = target;
        target = swap;
        remaining >>= digit_bits;
        shift += digit_bits;
    }
    while (remaining != 0);
    if (source != workspace->events)
    {
        memcpy(workspace->events, source, count * sizeof(dtf_event));
    }
}

/* Binary64 estimate accepted only when its conservative absolute error interval
 * is strictly between adjacent centers. Nonnegative validated coordinates,
 * y in edge range, round-to-nearest binary64 and no contraction. 32 eps W
 * covers subtraction, division, multiplication, addition (including absolute
 * subnormal errors). Ambiguous estimates go to the unchanged exact kernel. */
static size_t fast_key(const pf_scan_edge *edge, size_t width, double y,
                       bool *hit, pf_cost_stats *stats, const dtf_edge_cache *c)
{
    if ((c->key&2u) && width <= (size_t)1073741824u)
    {
        const double x = edge->lower_point.x + (y - edge->lower_point.y) * c->slope;
        if (x >= 0.0 && x <= (double)width)
        {
            const size_t q = pf_center_bound(x, false);
            const double err = 32.0 * DBL_EPSILON * (double)width;
            if ((q == 0 || x - ((double)q - 0.5) > err) &&
                (q == width || ((double)q + 0.5) - x > err))
            {
                *hit = false;
                PF_STATS_ADD(stats, crossing_searches, 1);
                return q;
            }
        }
    }
    return pf_crossing_key(edge, width, y, hit, stats);
}

/* Doubled coordinates <= 2^21: exact products and sums fit in int64_t.
 * x*2 = numerator/dy; first center at or right of crossing is ceil((numerator-dy)/(2dy)). */
static size_t grid_key(const dtf_edge_cache *c, size_t width, size_t row, bool *hit)
{
    const int64_t den = 2*c->dy;
    const int64_t num = (int64_t)c->ax*c->dy + ((int64_t)(2u*row+1u)-c->ay)*c->dx - c->dy;
    if (num < 0) { *hit = false; return 0; }
    const int64_t top = num+den-1;
    const size_t q = top <= UINT32_MAX ? (size_t)((uint32_t)top/(uint32_t)den) : (size_t)(top/den);
    *hit = q < width && num == (int64_t)q*den;
    return q;
}

/* Exact keys and center hits use the common binary64 predicates. */
static size_t append_events(const pf_scan_edge *edge, double y, size_t width,
                            dtf_event *events, size_t count, pf_cost_stats *stats, const dtf_edge_cache *cached, size_t row)
{
    if (edge->lower_point.y == edge->upper_point.y)
    {
        const double xs[2] = {edge->lower_point.x, edge->upper_point.x};
        for (size_t j = 0; j < 2; ++j)
        {
            const size_t q = pf_center_bound(xs[j], false);
            if (q < width && pf_center_bound(xs[j], true) != q)
                events[count++] = event_make(q,edge->polygon_index,DTF_POINT);
        }
        return count;
    }
    bool hit;
    const size_t q = (cached->key&1u) ? grid_key(cached, width, row, &hit) : fast_key(edge, width, y, &hit, stats, cached);
    unsigned int flags = (y < edge->upper_point.y ? DTF_PLUS : 0u) |
                         (y > edge->lower_point.y ? DTF_MINUS : 0u) |
                         (hit ? DTF_POINT : 0u);
    events[count++] = event_make(q,edge->polygon_index,flags);
    return count;
}

static uint32_t winner_label(const pf_polygon *polygons, dtf_scan_workspace *ws,
                             size_t plus, size_t minus, size_t point)
{
    /* Zero encoding decodes to SIZE_MAX by unsigned subtraction. Only decode
     * complete event groups, never intermediate XOR values. */
    size_t winner = plus == minus ? plus - 1u : pf_choose_winner(polygons, ws->states, plus - 1u, minus - 1u);
    if (point != PF_NO_INDEX) winner = pf_choose_winner(polygons, ws->states, winner, point);
    return winner != PF_NO_INDEX && polygons[winner].operation == PF_OPERATION_PAINT ?
           polygons[winner].class_id : 0;
}

static void write_span(dtf_scan_workspace *ws, pf_span_writer *writer, size_t row,
                       size_t begin, size_t end, uint32_t label)
{
    if (begin < end)
    {
        PF_COST_ADD(ws, spans, 1);
        PF_COST_ADD(ws, pixel_writes, end - begin);
        pf_write_span(writer, row, begin, end, label);
    }
}

/* Flush a run only at label changes. For stable rows the scratch array holds
 * at most two transitions per nonhorizontal active edge, plus a separate tail. */
static void transition(dtf_scan_workspace *ws, pf_span_writer *writer, size_t row,
                       size_t q, uint32_t next, size_t *begin, uint32_t *label,
                       bool cache, size_t *span_count)
{
    if (next == *label) return;
    if (*begin < q)
    {
        write_span(ws, writer, row, *begin, q, *label);
        if (cache)
            ++*span_count;
    }
    *begin = q;
    *label = next;
}

static size_t resolve_row(const pf_polygon *polygons, dtf_scan_workspace *ws,
                          pf_span_writer *writer, size_t row, size_t count,
                          bool cache, uint32_t *tail)
{
    sort_columns(ws, count);
    size_t plus = 0, minus = 0, begin = 0, spans = 0;
    uint32_t label = 0;
    const size_t width = writer->raster->width;
    for (size_t j = 0; j < count; )
    {
        const size_t q = ws->events[j].column;
        size_t point = PF_NO_INDEX;
        do
        {
            const dtf_event event = ws->events[j++];
            const size_t i = event_index(event);
            const size_t delta = ws->states[i].boundary_count;
            if (event_flags(event) & DTF_PLUS) plus ^= delta;
            if (event_flags(event) & DTF_MINUS) minus ^= delta;
            if (event_flags(event) & DTF_POINT)
            {
                point = pf_choose_winner(polygons, ws->states, point, i);
                PF_COST_ADD(ws, candidate_updates, 1);
            }
        } while (j < count && ws->events[j].column == q);
        PF_COST_ADD(ws, event_groups, 1);
        if (q == width) break; /* sentinel is processed but never decoded */
        const uint32_t inside = winner_label(polygons, ws, plus, minus, PF_NO_INDEX);
        const uint32_t at_point = point == PF_NO_INDEX ? inside : winner_label(polygons, ws, plus, minus, point);
        transition(ws, writer, row, q, at_point, &begin, &label, cache, &spans);
        if (point != PF_NO_INDEX)
            transition(ws, writer, row, q + 1u, inside, &begin, &label, cache, &spans);
    }
    write_span(ws, writer, row, begin, width, label);
    if(cache && begin<width) ++spans;
    *tail = label;
    return spans;
}

static size_t resolve_uniform(dtf_scan_workspace *ws, pf_span_writer *writer, size_t row,
                            size_t count, bool cache, uint32_t *tail, uint32_t uniform)
{
    sort_columns(ws, count);
    unsigned int state=0;
    size_t begin=0, spans=0;
    uint32_t label=0;
    const size_t width=writer->raster->width;
    for (size_t j=0; j<count; ) {
        const size_t q=ws->events[j].column;
        unsigned int flags=event_flags(ws->events[j++]);
        unsigned int flip=flags&3u;
        bool point=(flags&DTF_POINT)!=0;
        if(point) PF_COST_ADD(ws,candidate_updates,1);
        while (j<count && ws->events[j].column==q) {
            flags=event_flags(ws->events[j++]);
            flip ^= flags&3u;
            if(flags&DTF_POINT) { point=true; PF_COST_ADD(ws,candidate_updates,1); }
        }
        state ^= flip;
        PF_COST_ADD(ws,event_groups,1);
        if(q==width) break;
        const uint32_t inside=state ? uniform : 0;
        const uint32_t at_point=point ? uniform : inside;
        transition(ws,writer,row,q,at_point,&begin,&label,cache,&spans);
        if(point) transition(ws,writer,row,q+1u,inside,&begin,&label,cache,&spans);
    }
    write_span(ws,writer,row,begin,width,label);
    if(cache && begin<width) ++spans;
    *tail=label;
    return spans;
}

/* When there are no endpoint or center-hit events, the two perturbed
 * states coincide. Resolve a complete equal-column group with one XOR. */
static size_t resolve_interior(const pf_polygon *polygons,dtf_scan_workspace *ws,
                               pf_span_writer *writer,size_t row,size_t count,bool cache,
                               uint32_t *tail,uint32_t uniform)
{
    const size_t width=writer->raster->width;
    size_t begin=0,spans=0;uint32_t label=0;
    if(count==2u && uniform) {
        size_t a=ws->events[0].column,b=ws->events[1].column;
        if(a>b){size_t t=a;a=b;b=t;}
        PF_COST_ADD(ws,event_groups,a==b?1u:2u);
        if(a<b){transition(ws,writer,row,a,uniform,&begin,&label,cache,&spans);
                transition(ws,writer,row,b,0,&begin,&label,cache,&spans);}
    } else {
        sort_columns(ws,count);size_t state=0;
        for(size_t j=0;j<count;) {
            const size_t q=ws->events[j].column;
            if(uniform) {
                size_t first=j++;while(j<count&&ws->events[j].column==q)++j;
                state^=(j-first)&1u;
            } else {
                do{state^=ws->states[event_index(ws->events[j++])].boundary_count;}while(j<count&&ws->events[j].column==q);
            }
            PF_COST_ADD(ws,event_groups,1);
            if(q==width)break;
            const uint32_t next=uniform?(state?uniform:0):winner_label(polygons,ws,state,state,PF_NO_INDEX);
            transition(ws,writer,row,q,next,&begin,&label,cache,&spans);
        }
    }
    write_span(ws,writer,row,begin,width,label);if(cache && begin<width) ++spans;*tail=label;return spans;
}
static void replay_row(dtf_scan_workspace *ws, pf_span_writer *writer, size_t row,
                       size_t count, uint32_t tail)
{
    pf_copy_final_row(writer,row);
    PF_COST_ADD(ws,scan_rows,1);
    PF_COST_ADD(ws,pixel_writes,writer->raster->width);
    PF_COST_ADD(ws,spans,count);
    (void)tail;(void)count;

}

static size_t collect_events(dtf_scan_workspace *ws, size_t *head, size_t row, size_t width, size_t height, size_t *cache_end, size_t first, size_t *pending, size_t *next_row)
{
    size_t i = first;
    while (i != PF_NO_INDEX)
    {
        const size_t next = ws->edges[i].next;
        ws->edges[i].next = *head;
        *head = i;
        i = next;
        if (!ws->row_heads && (i==PF_NO_INDEX || pf_center_bound(ws->edges[i].lower_point.y,false)!=row)) break;
    }
    if (!ws->row_heads && first!=PF_NO_INDEX) {
        *pending=i;
        *next_row=i==PF_NO_INDEX?height:pf_center_bound(ws->edges[i].lower_point.y,false);
    }
    size_t count = 0;
    *cache_end = height;
#if POLYGON_FILL_ENABLE_COST_STATS
    uint64_t active = 0;
#endif
    const double y = (double)row + 0.5;
    size_t *link = head;
    while (*link != PF_NO_INDEX)
    {
        pf_scan_edge *edge = &ws->edges[*link];
        if (edge->end_row <= row) *link = edge->next;
        else
        {
#if POLYGON_FILL_ENABLE_COST_STATS
            ++active;
#endif
            dtf_edge_cache *cached = &ws->edge_cache[*link];
            if (row < cached->until) {
                ws->events[count++] = event_make((size_t)(cached->key>>3),edge->polygon_index,3u|((unsigned int)cached->key&4u));
            } else {
                const size_t old_count = count;
                count = append_events(edge, y, width, ws->events, count, PF_SCAN_STATS(ws), cached, row);
                cached->until = row + 1u;
                if (edge->lower_point.y != edge->upper_point.y && y > edge->lower_point.y &&
                    y < edge->upper_point.y) {
                    const size_t stop = pf_center_bound(edge->upper_point.y, false);
                    const dtf_event event = ws->events[old_count];
                    if (edge->lower_point.x == edge->upper_point.x) {
                        cached->until = stop;
                    } else if (!(event_flags(event) & DTF_POINT) && stop>row+1u && (cached->key&1u) &&
                               4*llabs(cached->dx)<cached->dy) {
                        const int64_t den=2*cached->dy;
                        const int64_t num=(int64_t)cached->ax*cached->dy+((int64_t)(2u*row+1u)-cached->ay)*cached->dx-cached->dy;
                        const int64_t q=(int64_t)event.column;
                        const int64_t step=2*llabs(cached->dx);
                        const int64_t dist=cached->dx>0?q*den-num:num-(q-1)*den;
                        if(cached->dx<0 && q==0)cached->until=stop;
                        else if(step>0&&dist>step) {
                            const size_t len=(size_t)((dist+step-1)/step);
                            cached->until=len<stop-row?row+len:stop;
                        }
                    } else if (!(event_flags(event) & DTF_POINT) && stop > row + 3u &&
                               4.0 * fabs(edge->upper_point.x-edge->lower_point.x) < edge->upper_point.y-edge->lower_point.y) {
                        size_t last = row + 7u;
                        if (last >= stop) last = stop - 1u;
                        bool hit;
                        size_t q = (cached->key&1u) ? grid_key(cached, width, last, &hit) : fast_key(edge, width, (double)last + 0.5, &hit, PF_SCAN_STATS(ws), cached);
                        if (!hit && q == event.column) cached->until = last + 1u;
                    }
                    cached->key = (cached->key&3u) | ((uint64_t)event.column<<3) | (event_flags(event)&4u);
                }
            }
            if (cached->until < *cache_end) *cache_end = cached->until;
            link = &edge->next;
        }
    }
    PF_COST_ADD(ws, active_edges, active);
    PF_COST_MAX(ws, peak_active_edges, active);
    PF_COST_ADD(ws, events, count);
    PF_COST_ADD(ws, scan_rows, 1);
    return count;
}

/* Logical rows remain independently accounted for and audited. Contiguous
 * unpadded background bands can be committed by a single library fill. */
static void zero_band(dtf_scan_workspace *ws, pf_span_writer *writer, size_t begin, size_t end)
{
    pf_write_background_band(writer,begin,end);
    PF_COST_ADD(ws,spans,end-begin);
    PF_COST_ADD(ws,pixel_writes,(end-begin)*writer->raster->width);
    PF_COST_ADD(ws,scan_rows,end-begin);
}

void dtf_scan_execute(const pf_polygon *polygons, size_t polygon_count,
                      pf_span_writer *writer, dtf_scan_workspace *ws)
{
    const size_t height = writer->raster->height;
    const size_t width = writer->raster->width;
    if (polygon_count == 0) {
        zero_band(ws,writer,0,height);
        return;
    }
    uint32_t uniform = polygons[0].class_id;
    for (size_t i=0; i<polygon_count; ++i) {
        if (ws->parent_indices[i] != PF_NO_INDEX || polygons[i].class_id != uniform ||
            polygons[i].operation != PF_OPERATION_PAINT) { uniform=0; break; }
    }
    size_t pending=prepare_scan(polygons, polygon_count, height, ws);
    size_t next_row=pending==PF_NO_INDEX?height:pf_center_bound(ws->edges[pending].lower_point.y,false);
    size_t head = PF_NO_INDEX, cache_end = 0, spans = 0;
    uint32_t tail = 0;
    for (size_t row = 0; row < height; ++row)
    {
        const size_t first=ws->row_heads?ws->row_heads[row]:(row==next_row?pending:PF_NO_INDEX);
        if (head==PF_NO_INDEX && first==PF_NO_INDEX) {
            size_t end=next_row;
            if(ws->row_heads){end=row+1u;while(end<height && ws->row_heads[end]==PF_NO_INDEX) ++end;}
            zero_band(ws,writer,row,end);
            row=end-1u;
            continue;
        }
        if (row < cache_end && first == PF_NO_INDEX)
            replay_row(ws, writer, row, spans, tail);
        else
        {
            const size_t count = collect_events(ws, &head, row, width, height, &cache_end, first, &pending, &next_row);
            bool interior=true;
            for(size_t j=0;j<count;++j)if(event_flags(ws->events[j])!=3u){interior=false;break;}
            const bool cache=cache_end>row+1u;
            if(interior)spans=resolve_interior(polygons,ws,writer,row,count,cache,&tail,uniform);
            else spans = uniform ? resolve_uniform(ws, writer, row, count, cache, &tail, uniform) :
                 resolve_row(polygons, ws, writer, row, count, cache, &tail);
        }
    }
}
