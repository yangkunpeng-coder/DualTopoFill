#ifndef PF_SCAN_TYPES_H
#define PF_SCAN_TYPES_H

#include "polygon_fill_types.h"
#include <stdbool.h>

/* 内部事件：奇偶翻转与闭边界的进入、退出相互独立。 */
typedef enum pf_event_kind
{
    PF_EVENT_TOGGLE,
    PF_EVENT_BOUNDARY_BEGIN,
    PF_EVENT_BOUNDARY_END
} pf_event_kind;

typedef struct pf_scan_event
{
    size_t column;
    size_t polygon_index;
    pf_event_kind kind;
} pf_scan_event;

/* 扫描边：lower/upper 已按 Y 升序归一，保证采样行与边的交点唯一。
 * end_row 是这条边最后一个可能产生事件的行；next 用于活动边链表。 */
typedef struct pf_scan_edge
{
    pf_point lower_point;
    pf_point upper_point;
    size_t polygon_index;
    size_t end_row;
    size_t next;
} pf_scan_edge;

/* 每个多边形的扫描状态：depth 是父链深度，boundary_count 是按父链异或
 * 差分的边界掩码，parity 记录当前的奇偶翻转。 */
typedef struct pf_scan_state
{
    size_t depth;
    size_t boundary_count;
    bool parity;
} pf_scan_state;

#define PF_NO_INDEX SIZE_MAX

#endif
