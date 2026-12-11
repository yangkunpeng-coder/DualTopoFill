#ifndef PF_RASTER_WRITE_H
#define PF_RASTER_WRITE_H
#include <string.h>

#include "polygon_fill_types.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* 内部构建开关：0 为正式写入，1 为逐像素写入审计。所有使用方必须一致。 */
#ifndef POLYGON_FILL_ENABLE_WRITE_AUDIT
#define POLYGON_FILL_ENABLE_WRITE_AUDIT 0
#endif

#if POLYGON_FILL_ENABLE_WRITE_AUDIT != 0 && POLYGON_FILL_ENABLE_WRITE_AUDIT != 1
#error POLYGON_FILL_ENABLE_WRITE_AUDIT must be 0 or 1
#endif

/**
 * 最终区间写入状态。raster 由调用者持有，整个写入过程保持有效且描述不变。
 * 审计构建额外使用调用者提供的连续计数数组，每个逻辑像素一个 C 字节。
 * 计数区与输出缓冲区、描述符及 writer 不得重叠，不要求事先清零。
 */
typedef struct pf_span_writer
{
    const pf_raster *raster;
#if POLYGON_FILL_ENABLE_WRITE_AUDIT
    unsigned char *counts;
    size_t pixel_count;
    bool invalid_span;
    bool require_order;
    size_t next_row;
    size_t next_column;
#endif
} pf_span_writer;

#if POLYGON_FILL_ENABLE_WRITE_AUDIT

typedef struct pf_write_audit_result
{
    size_t missing_pixels;
    size_t duplicate_pixels;
    bool invalid_span;
} pf_write_audit_result;

/**
 * 初始化审计状态，count_capacity 以 unsigned char 元素计量。
 * raster 必须指向有效描述符；pixels 至少容纳 (height-1)*stride_pixels+width 个元素。
 * 调用者保证各对象实际长度、对齐及不重叠；本函数仅检查可判定的参数和尺寸。
 * 成功时只清零计数区，不接触输出；失败时不修改 writer、计数区或输出。
 */
static inline bool pf_write_audit_init(pf_span_writer *writer, const pf_raster *raster,
                                       unsigned char *counts, size_t count_capacity)
{
    if (writer == NULL || raster == NULL || counts == NULL || raster->pixels == NULL)
    {
        return false;
    }
    const size_t width = raster->width;
    const size_t height = raster->height;
    const size_t stride = raster->stride_pixels;
    if (width == 0 || height == 0 || stride < width || raster->background_value != 0)
    {
        return false;
    }
    if (height > SIZE_MAX / width || height - 1 > (SIZE_MAX - width) / stride)
    {
        return false;
    }
    const size_t pixel_count = width * height;
    const size_t storage_count = (height - 1) * stride + width;
    if (storage_count > SIZE_MAX / sizeof(uint32_t) || count_capacity < pixel_count)
    {
        return false;
    }
    for (size_t pixel_index = 0; pixel_index < pixel_count; ++pixel_index)
    {
        counts[pixel_index] = 0;
    }
    writer->raster = raster;
    writer->counts = counts;
    writer->pixel_count = pixel_count;
    writer->invalid_span = false;
    writer->require_order = false;
    writer->next_row = 0;
    writer->next_column = 0;
    return true;
}

/** 统计漏写及重复写入的不同像素数。writer 必须已经成功初始化。 */
static inline pf_write_audit_result pf_write_audit_finish(const pf_span_writer *writer)
{
    const bool incomplete_order = writer->require_order &&
        (writer->next_row != writer->raster->height || writer->next_column != 0);
    pf_write_audit_result result = {0, 0, writer->invalid_span || incomplete_order};
    for (size_t pixel_index = 0; pixel_index < writer->pixel_count; ++pixel_index)
    {
        if (writer->counts[pixel_index] == 0)
        {
            ++result.missing_pixels;
        }
        else if (writer->counts[pixel_index] > 1)
        {
            ++result.duplicate_pixels;
        }
    }
    return result;
}

#endif

/**
 * 写入一行的半开整数区间 [begin, end)，label 为类别（0 为背景）。
 * DualTopoFill 只输出最终标签；基线允许按优先级覆盖。
 * Release 前置条件：0 <= row_index < height，0 <= begin <= end <= width，
 * raster 的尺寸、步长、缓冲区容量和乘加范围均已验证。空区间不写入。
 * 审计构建必须先调用 pf_write_audit_init；非法区间记为失败且不访问输出。
 * 所有正式输出必须通过此函数；禁止另行清屏或直接写 pixels。
 */
static inline void pf_write_span(pf_span_writer *writer, size_t row_index, size_t begin, size_t end,
                                  uint32_t label)
{
    const pf_raster *raster = writer->raster;
#if POLYGON_FILL_ENABLE_WRITE_AUDIT
    if (row_index >= raster->height || begin > end || end > raster->width)
    {
        writer->invalid_span = true;
        return;
    }
#endif
    if (begin == end)
    {
        return;
    }
#if POLYGON_FILL_ENABLE_WRITE_AUDIT
    /* 扫描专项要求区间按行、列连续输出，独立于逐像素写入计数。 */
    if (writer->require_order)
    {
        if (row_index != writer->next_row || begin != writer->next_column)
        {
            writer->invalid_span = true;
        }
        writer->next_row = end == raster->width ? row_index + 1 : row_index;
        writer->next_column = end == raster->width ? 0 : end;
    }
#endif
    uint32_t *row = raster->pixels + row_index * raster->stride_pixels;
#if POLYGON_FILL_ENABLE_WRITE_AUDIT
    unsigned char *count_row = writer->counts + row_index * raster->width;
#endif
#if !POLYGON_FILL_ENABLE_WRITE_AUDIT && defined(DTF_FAST_ZERO)
    if (label == 0) {
        memset(row + begin, 0, (end - begin) * sizeof(uint32_t));
        return;
    }
#endif
    for (size_t column = begin; column < end; ++column)
    {
#if POLYGON_FILL_ENABLE_WRITE_AUDIT
        // 0/1/2 分别表示未写、恰好一次、至少两次；饱和防止计数回绕。
        if (count_row[column] < 2)
        {
            ++count_row[column];
        }
#endif
        row[column] = label;
    }
}

/* A full background band; same logical write and row-order contract as
 * pf_write_span, including padded rasters. */
static inline void pf_write_background_band(pf_span_writer *writer, size_t begin, size_t end)
{
    const size_t width=writer->raster->width;
#if !POLYGON_FILL_ENABLE_WRITE_AUDIT
    if (writer->raster->stride_pixels==width) {
        memset(writer->raster->pixels+begin*width,0,(end-begin)*width*sizeof(uint32_t));
        return;
    }
#endif
    for (size_t row=begin;row<end;++row) pf_write_span(writer,row,0,width,0);
}

/* Reuse an immediately preceding finalized row. Copy the logical width only;
 * the source is read-only and cannot overlap the destination. */
static inline void pf_copy_final_row(pf_span_writer *writer,size_t row)
{
    const pf_raster *raster=writer->raster;
#if POLYGON_FILL_ENABLE_WRITE_AUDIT
    if(row==0 || row>=raster->height) {writer->invalid_span=true;return;}
    if(writer->require_order) {
        if(writer->next_row!=row||writer->next_column!=0)writer->invalid_span=true;
        writer->next_row=row+1u;writer->next_column=0;
    }
    for(size_t column=0;column<raster->width;++column) {
        unsigned char *dst=&writer->counts[row*raster->width+column];
        if(writer->counts[(row-1u)*raster->width+column]!=1)writer->invalid_span=true;
        if(*dst<2)++*dst;
    }
#endif
    memcpy(raster->pixels+row*raster->stride_pixels,raster->pixels+(row-1u)*raster->stride_pixels,raster->width*sizeof(uint32_t));
}

#endif
