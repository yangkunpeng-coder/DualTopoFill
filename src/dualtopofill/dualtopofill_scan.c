/*
 * dualtopofill_scan.c — DualTopoFill 全局扫描内核
 *
 * 一次全局扫描为每个逻辑像素确定唯一标签：边事件按列分组，用双符号
 * 扰动（plus/minus）和父链异或差分做覆盖计数，边界事件再参与一次
 * 候选比较。整数快路径（grid_key）与浮点快路径（fast_key）只在能证明
 * 与精确谓词一致时才启用，否则退回公共的二进制64谓词。
 *
 * 关键不变量：
 * - 事件编码 dtf_event.encoded 的低 3 位是标志，高位是边索引。
 * - 列等于 width 的事件是哨兵，只参与分组，不参与解码。
 * - 边缓存 dtf_edge_cache.key 的 bit0/bit1 表示整数/浮点快路径可用，
 *   bit2 与更高位缓存命中点事件；valid_until_row 之前的行可直接复用。
 */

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

/*
 * 扫描前预处理：构建边表与行头，并为每条边结算快路径缓存。
 *
 * 无行头模式（H > 2E）下把同列事件按插入顺序串成链表，返回首个待处理
 * 索引；有行头模式直接返回 PF_NO_INDEX，由行头驱动逐行取边。
 */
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
        dtf_edge_cache *cache = &workspace->edge_cache[i];
        const pf_scan_edge *edge = &workspace->edges[i];
        cache->valid_until_row = 0;
        const double lower_x2 = 2.0 * edge->lower_point.x, lower_y2 = 2.0 * edge->lower_point.y;
        const double upper_x2 = 2.0 * edge->upper_point.x, upper_y2 = 2.0 * edge->upper_point.y;
        cache->key = 0;
        if (lower_x2 <= 2097152.0 && lower_y2 <= 2097152.0 && upper_x2 <= 2097152.0 && upper_y2 <= 2097152.0 && upper_y2 > lower_y2 &&
            lower_x2 == (double)(int64_t)lower_x2 && lower_y2 == (double)(int64_t)lower_y2 &&
            upper_x2 == (double)(int64_t)upper_x2 && upper_y2 == (double)(int64_t)upper_y2) {
            cache->start_x2 = (int32_t)lower_x2; cache->start_y2 = (int32_t)lower_y2;
            cache->delta_x = (int32_t)upper_x2 - cache->start_x2; cache->delta_y = (int32_t)upper_y2 - cache->start_y2;
            cache->key = 1;
        } else if (nearest && edge->lower_point.x != edge->upper_point.x && edge->upper_point.y-edge->lower_point.y >= DBL_MIN) {
            cache->slope = (edge->upper_point.x-edge->lower_point.x)/(edge->upper_point.y-edge->lower_point.y);
            cache->key = (isfinite(cache->slope) && fabs(cache->slope) >= DBL_MIN) ? 2u : 0u;
        }
    }
    return pending;
}

/* 事件按列比较，只用于短表的插入排序；相等列保持插入顺序。 */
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
 * sample_y in edge range, round-to-nearest binary64 and no contraction. 32 eps W
 * covers subtraction, division, multiplication, addition (including absolute
 * subnormal errors). Ambiguous estimates go to the unchanged exact kernel. */
static size_t fast_key(const pf_scan_edge *edge, size_t width, double sample_y,
                       bool *hit, pf_cost_stats *stats, const dtf_edge_cache *cache)
{
    if ((cache->key&2u) && width <= (size_t)1073741824u)
    {
        const double crossing_x = edge->lower_point.x + (sample_y - edge->lower_point.y) * cache->slope;
        if (crossing_x >= 0.0 && crossing_x <= (double)width)
        {
            const size_t column = pf_center_bound(crossing_x, false);
            const double err = 32.0 * DBL_EPSILON * (double)width;
            if ((column == 0 || crossing_x - ((double)column - 0.5) > err) &&
                (column == width || ((double)column + 0.5) - crossing_x > err))
            {
                *hit = false;
                PF_STATS_ADD(stats, crossing_searches, 1);
                return column;
            }
        }
    }
    return pf_crossing_key(edge, width, sample_y, hit, stats);
}

/* Doubled coordinates <= 2^21: exact products and sums fit in int64_t.
 * crossing_x*2 = numerator/delta_y; first center at or right of the crossing is
 * ceil((numerator-delta_y)/(2*delta_y)). */
static size_t grid_key(const dtf_edge_cache *cache, size_t width, size_t row, bool *hit)
{
    const int64_t denominator = 2*cache->delta_y;
    const int64_t numerator = (int64_t)cache->start_x2*cache->delta_y + ((int64_t)(2u*row+1u)-cache->start_y2)*cache->delta_x - cache->delta_y;
    if (numerator < 0) { *hit = false; return 0; }
    const int64_t ceil_numerator = numerator+denominator-1;
    const size_t column = ceil_numerator <= UINT32_MAX ? (size_t)((uint32_t)ceil_numerator/(uint32_t)denominator) : (size_t)(ceil_numerator/denominator);
    *hit = column < width && numerator == (int64_t)column*denominator;
    return column;
}

/* Exact keys and center hits use the common binary64 predicates. */
static size_t append_events(const pf_scan_edge *edge, double sample_y, size_t width,
                            dtf_event *events, size_t count, pf_cost_stats *stats, const dtf_edge_cache *cached, size_t row)
{
    if (edge->lower_point.y == edge->upper_point.y)
    {
        const double xs[2] = {edge->lower_point.x, edge->upper_point.x};
        for (size_t j = 0; j < 2; ++j)
        {
            const size_t column = pf_center_bound(xs[j], false);
            if (column < width && pf_center_bound(xs[j], true) != column)
                events[count++] = event_make(column,edge->polygon_index,DTF_POINT);
        }
        return count;
    }
    bool hit;
    const size_t column = (cached->key&1u) ? grid_key(cached, width, row, &hit) : fast_key(edge, width, sample_y, &hit, stats, cached);
    unsigned int flags = (sample_y < edge->upper_point.y ? DTF_PLUS : 0u) |
                         (sample_y > edge->lower_point.y ? DTF_MINUS : 0u) |
                         (hit ? DTF_POINT : 0u);
    events[count++] = event_make(column,edge->polygon_index,flags);
    return count;
}

/*
 * 由 plus/minus/point 三个候选解码出最终标签。
 * 零编码按无符号减法解出 SIZE_MAX，因此只能在完整事件组上解码。
 */
static uint32_t winner_label(const pf_polygon *polygons, dtf_scan_workspace *workspace,
                             size_t plus, size_t minus, size_t point)
{
    /* Zero encoding decodes to SIZE_MAX by unsigned subtraction. Only decode
     * complete event groups, never intermediate XOR values. */
    size_t winner = plus == minus ? plus - 1u : pf_choose_winner(polygons, workspace->states, plus - 1u, minus - 1u);
    if (point != PF_NO_INDEX) winner = pf_choose_winner(polygons, workspace->states, winner, point);
    return winner != PF_NO_INDEX && polygons[winner].operation == PF_OPERATION_PAINT ?
           polygons[winner].class_id : 0;
}

/*
 * 写出一段同标签的连续像素，并累计跨度数与逻辑像素写入数。
 * 空区间直接跳过，保证"每个逻辑像素恰好写一次"的统计口径。
 */
static void write_span(dtf_scan_workspace *workspace, pf_span_writer *writer, size_t row,
                       size_t begin, size_t end, uint32_t label)
{
    if (begin < end)
    {
        PF_COST_ADD(workspace, spans, 1);
        PF_COST_ADD(workspace, pixel_writes, end - begin);
        pf_write_span(writer, row, begin, end, label);
    }
}

/* Flush a run only at label changes. For stable rows the scratch array holds
 * at most two transitions per nonhorizontal active edge, plus a separate tail. */
static void transition(dtf_scan_workspace *workspace, pf_span_writer *writer, size_t row,
                       size_t column, uint32_t next, size_t *begin, uint32_t *label,
                       bool cache, size_t *span_count)
{
    if (next == *label) return;
    if (*begin < column)
    {
        write_span(workspace, writer, row, *begin, column, *label);
        if (cache)
            ++*span_count;
    }
    *begin = column;
    *label = next;
}

/*
 * 通用行解析：把同列事件分组解码。
 *
 * plus/minus 两条异或链分别表示"闭区域"和"扰动后区域"的覆盖计数，
 * 二者相等处即外部；边界命中列在写完后额外补一个像素的候选标签。
 * 返回本行实际写出的跨度数，供行模板复用判断。
 */
static size_t resolve_row(const pf_polygon *polygons, dtf_scan_workspace *workspace,
                          pf_span_writer *writer, size_t row, size_t count,
                          bool cache, uint32_t *tail)
{
    sort_columns(workspace, count);
    size_t plus = 0, minus = 0, begin = 0, spans = 0;
    uint32_t label = 0;
    const size_t width = writer->raster->width;
    for (size_t event_cursor = 0; event_cursor < count; )
    {
        const size_t column = workspace->events[event_cursor].column;
        size_t point = PF_NO_INDEX;
        do
        {
            const dtf_event event = workspace->events[event_cursor++];
            const size_t edge_index = event_index(event);
            const size_t delta = workspace->states[edge_index].boundary_count;
            if (event_flags(event) & DTF_PLUS) plus ^= delta;
            if (event_flags(event) & DTF_MINUS) minus ^= delta;
            if (event_flags(event) & DTF_POINT)
            {
                point = pf_choose_winner(polygons, workspace->states, point, edge_index);
                PF_COST_ADD(workspace, candidate_updates, 1);
            }
        } while (event_cursor < count && workspace->events[event_cursor].column == column);
        PF_COST_ADD(workspace, event_groups, 1);
        if (column == width) break; /* sentinel is processed but never decoded */
        const uint32_t inside = winner_label(polygons, workspace, plus, minus, PF_NO_INDEX);
        const uint32_t at_point = point == PF_NO_INDEX ? inside : winner_label(polygons, workspace, plus, minus, point);
        transition(workspace, writer, row, column, at_point, &begin, &label, cache, &spans);
        if (point != PF_NO_INDEX)
            transition(workspace, writer, row, column + 1u, inside, &begin, &label, cache, &spans);
    }
    write_span(workspace, writer, row, begin, width, label);
    if(cache && begin<width) ++spans;
    *tail = label;
    return spans;
}

/*
 * 单一类别快速路径：所有 PAINT 环同类别且没有 HOLE 时，
 * 覆盖计数退化为奇偶翻转，不需要维护候选多边形。
 */
static size_t resolve_uniform(dtf_scan_workspace *workspace, pf_span_writer *writer, size_t row,
                            size_t count, bool cache, uint32_t *tail, uint32_t uniform)
{
    sort_columns(workspace, count);
    unsigned int state=0;
    size_t begin=0, spans=0;
    uint32_t label=0;
    const size_t width=writer->raster->width;
    for (size_t j=0; j<count; ) {
        const size_t column=workspace->events[j].column;
        unsigned int flags=event_flags(workspace->events[j++]);
        unsigned int flip=flags&3u;
        bool point=(flags&DTF_POINT)!=0;
        if(point) PF_COST_ADD(workspace,candidate_updates,1);
        while (j<count && workspace->events[j].column==column) {
            flags=event_flags(workspace->events[j++]);
            flip ^= flags&3u;
            if(flags&DTF_POINT) { point=true; PF_COST_ADD(workspace,candidate_updates,1); }
        }
        state ^= flip;
        PF_COST_ADD(workspace,event_groups,1);
        if(column==width) break;
        const uint32_t inside=state ? uniform : 0;
        const uint32_t at_point=point ? uniform : inside;
        transition(workspace,writer,row,column,at_point,&begin,&label,cache,&spans);
        if(point) transition(workspace,writer,row,column+1u,inside,&begin,&label,cache,&spans);
    }
    write_span(workspace,writer,row,begin,width,label);
    if(cache && begin<width) ++spans;
    *tail=label;
    return spans;
}

/* When there are no endpoint or center-hit events, the two perturbed
 * states coincide. Resolve a complete equal-column group with one XOR. */
static size_t resolve_interior(const pf_polygon *polygons,dtf_scan_workspace *workspace,
                               pf_span_writer *writer,size_t row,size_t count,bool cache,
                               uint32_t *tail,uint32_t uniform)
{
    const size_t width=writer->raster->width;
    size_t begin=0,spans=0;uint32_t label=0;
    if(count==2u && uniform) {
        size_t first_column=workspace->events[0].column, second_column=workspace->events[1].column;
        if(first_column>second_column){size_t swap_column=first_column;first_column=second_column;second_column=swap_column;}
        PF_COST_ADD(workspace,event_groups,first_column==second_column?1u:2u);
        if(first_column<second_column){transition(workspace,writer,row,first_column,uniform,&begin,&label,cache,&spans);
                transition(workspace,writer,row,second_column,0,&begin,&label,cache,&spans);}
    } else {
        sort_columns(workspace,count);size_t state=0;
        for(size_t j=0;j<count;) {
            const size_t column=workspace->events[j].column;
            if(uniform) {
                size_t first=j++;while(j<count&&workspace->events[j].column==column)++j;
                state^=(j-first)&1u;
            } else {
                do{state^=workspace->states[event_index(workspace->events[j++])].boundary_count;}while(j<count&&workspace->events[j].column==column);
            }
            PF_COST_ADD(workspace,event_groups,1);
            if(column==width)break;
            const uint32_t next=uniform?(state?uniform:0):winner_label(polygons,workspace,state,state,PF_NO_INDEX);
            transition(workspace,writer,row,column,next,&begin,&label,cache,&spans);
        }
    }
    write_span(workspace,writer,row,begin,width,label);if(cache && begin<width) ++spans;*tail=label;return spans;
}
/*
 * 行模板复用：上一行的事件集合与输出完全相同，直接复制像素与审计计数，
 * 跳过事件解码。
 */
static void replay_row(dtf_scan_workspace *workspace, pf_span_writer *writer, size_t row,
                       size_t count, uint32_t tail)
{
    pf_copy_final_row(writer,row);
    PF_COST_ADD(workspace,scan_rows,1);
    PF_COST_ADD(workspace,pixel_writes,writer->raster->width);
    PF_COST_ADD(workspace,spans,count);
    (void)tail;(void)count;

}

/*
 * 取一行的活动边并生成事件，同时把可复用的边快路径有效期向后推进。
 * 返回本行事件数；cache_end 输出缓存最早失效的行。
 */
static size_t collect_events(dtf_scan_workspace *workspace, size_t *head, size_t row, size_t width, size_t height, size_t *cache_end, size_t first, size_t *pending, size_t *next_row)
{
    size_t edge_index = first;
    while (edge_index != PF_NO_INDEX)
    {
        const size_t next = workspace->edges[edge_index].next;
        workspace->edges[edge_index].next = *head;
        *head = edge_index;
        edge_index = next;
        if (!workspace->row_heads && (edge_index==PF_NO_INDEX || pf_center_bound(workspace->edges[edge_index].lower_point.y,false)!=row)) break;
    }
    if (!workspace->row_heads && first!=PF_NO_INDEX) {
        *pending=edge_index;
        *next_row=edge_index==PF_NO_INDEX?height:pf_center_bound(workspace->edges[edge_index].lower_point.y,false);
    }
    size_t count = 0;
    *cache_end = height;
#if POLYGON_FILL_ENABLE_COST_STATS
    uint64_t active = 0;
#endif
    const double sample_y = (double)row + 0.5;
    size_t *link = head;
    while (*link != PF_NO_INDEX)
    {
        pf_scan_edge *edge = &workspace->edges[*link];
        if (edge->end_row <= row) *link = edge->next;
        else
        {
#if POLYGON_FILL_ENABLE_COST_STATS
            ++active;
#endif
            dtf_edge_cache *cached = &workspace->edge_cache[*link];
            if (row < cached->valid_until_row) {
                workspace->events[count++] = event_make((size_t)(cached->key>>3),edge->polygon_index,3u|((unsigned int)cached->key&4u));
            } else {
                const size_t old_count = count;
                count = append_events(edge, sample_y, width, workspace->events, count, PF_SCAN_STATS(workspace), cached, row);
                cached->valid_until_row = row + 1u;
                if (edge->lower_point.y != edge->upper_point.y && sample_y > edge->lower_point.y &&
                    sample_y < edge->upper_point.y) {
                    const size_t stop = pf_center_bound(edge->upper_point.y, false);
                    const dtf_event event = workspace->events[old_count];
                    if (edge->lower_point.x == edge->upper_point.x) {
                        cached->valid_until_row = stop;
                    } else if (!(event_flags(event) & DTF_POINT) && stop>row+1u && (cached->key&1u) &&
                               4*llabs(cached->delta_x)<cached->delta_y) {
                        const int64_t denominator=2*cached->delta_y;
                        const int64_t numerator=(int64_t)cached->start_x2*cached->delta_y+((int64_t)(2u*row+1u)-cached->start_y2)*cached->delta_x-cached->delta_y;
                        const int64_t column=(int64_t)event.column;
                        const int64_t step=2*llabs(cached->delta_x);
                        const int64_t dist=cached->delta_x>0?column*denominator-numerator:numerator-(column-1)*denominator;
                        if(cached->delta_x<0 && column==0)cached->valid_until_row=stop;
                        else if(step>0&&dist>step) {
                            const size_t len=(size_t)((dist+step-1)/step);
                            cached->valid_until_row=len<stop-row?row+len:stop;
                        }
                    } else if (!(event_flags(event) & DTF_POINT) && stop > row + 3u &&
                               4.0 * fabs(edge->upper_point.x-edge->lower_point.x) < edge->upper_point.y-edge->lower_point.y) {
                        size_t last = row + 7u;
                        if (last >= stop) last = stop - 1u;
                        bool hit;
                        size_t column = (cached->key&1u) ? grid_key(cached, width, last, &hit) : fast_key(edge, width, (double)last + 0.5, &hit, PF_SCAN_STATS(workspace), cached);
                        if (!hit && column == event.column) cached->valid_until_row = last + 1u;
                    }
                    cached->key = (cached->key&3u) | ((uint64_t)event.column<<3) | (event_flags(event)&4u);
                }
            }
            if (cached->valid_until_row < *cache_end) *cache_end = cached->valid_until_row;
            link = &edge->next;
        }
    }
    PF_COST_ADD(workspace, active_edges, active);
    PF_COST_MAX(workspace, peak_active_edges, active);
    PF_COST_ADD(workspace, events, count);
    PF_COST_ADD(workspace, scan_rows, 1);
    return count;
}

/* Logical rows remain independently accounted for and audited. Contiguous
 * unpadded background bands can be committed by a single library fill. */
/*
 * 整段无事件的行区间一次性填背景：整段逻辑像素写入，按行累计跨度与写入数。
 */
static void zero_band(dtf_scan_workspace *workspace, pf_span_writer *writer, size_t begin, size_t end)
{
    pf_write_background_band(writer,begin,end);
    PF_COST_ADD(workspace,spans,end-begin);
    PF_COST_ADD(workspace,pixel_writes,(end-begin)*writer->raster->width);
    PF_COST_ADD(workspace,scan_rows,end-begin);
}

/*
 * 扫描主循环：逐行取活动边、收集事件、按行内事件特征选择解析路径，
 * 最后写出一整行。
 *
 * 行内事件全为端点（标志位等于 3）且无奇偶歧义时走 resolve_interior，
 * 全同类别走 resolve_uniform，否则走通用 resolve_row。
 */
void dtf_scan_execute(const pf_polygon *polygons, size_t polygon_count,
                      pf_span_writer *writer, dtf_scan_workspace *workspace)
{
    const size_t height = writer->raster->height;
    const size_t width = writer->raster->width;
    if (polygon_count == 0) {
        zero_band(workspace,writer,0,height);
        return;
    }
    uint32_t uniform = polygons[0].class_id;
    for (size_t i=0; i<polygon_count; ++i) {
        if (workspace->parent_indices[i] != PF_NO_INDEX || polygons[i].class_id != uniform ||
            polygons[i].operation != PF_OPERATION_PAINT) { uniform=0; break; }
    }
    size_t pending=prepare_scan(polygons, polygon_count, height, workspace);
    size_t next_row=pending==PF_NO_INDEX?height:pf_center_bound(workspace->edges[pending].lower_point.y,false);
    size_t head = PF_NO_INDEX, cache_end = 0, spans = 0;
    uint32_t tail = 0;
    for (size_t row = 0; row < height; ++row)
    {
        const size_t first=workspace->row_heads?workspace->row_heads[row]:(row==next_row?pending:PF_NO_INDEX);
        if (head==PF_NO_INDEX && first==PF_NO_INDEX) {
            size_t end=next_row;
            if(workspace->row_heads){end=row+1u;while(end<height && workspace->row_heads[end]==PF_NO_INDEX) ++end;}
            zero_band(workspace,writer,row,end);
            row=end-1u;
            continue;
        }
        if (row < cache_end && first == PF_NO_INDEX)
            replay_row(workspace, writer, row, spans, tail);
        else
        {
            const size_t count = collect_events(workspace, &head, row, width, height, &cache_end, first, &pending, &next_row);
            bool interior=true;
            for(size_t j=0;j<count;++j)if(event_flags(workspace->events[j])!=3u){interior=false;break;}
            const bool cache=cache_end>row+1u;
            if(interior)spans=resolve_interior(polygons,workspace,writer,row,count,cache,&tail,uniform);
            else spans = uniform ? resolve_uniform(workspace, writer, row, count, cache, &tail, uniform) :
                 resolve_row(polygons, workspace, writer, row, count, cache, &tail);
        }
    }
}
