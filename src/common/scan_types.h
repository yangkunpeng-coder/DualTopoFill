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

typedef struct pf_scan_edge
{
    pf_point lower_point;
    pf_point upper_point;
    size_t polygon_index;
    size_t end_row;
    size_t next;
} pf_scan_edge;

typedef struct pf_scan_state
{
    size_t depth;
    size_t boundary_count;
    bool parity;
} pf_scan_state;

#define PF_NO_INDEX SIZE_MAX

#endif
