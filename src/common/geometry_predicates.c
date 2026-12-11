/*
 * geometry_predicates.c — 精确几何谓词
 *
 * 提供方向判定（orientation）、中点比较和精确整数运算。所有谓词都以
 * "像素中心"为采样点，并按 binary64 逐步舍入的契约计算；凡是可能落在
 * 舍入临界上的判断，都退回到精确整数路径（exact_integer）而不是放宽误差。
 *
 * 该文件不分配内存，也不依赖工作区；统计计数通过 pf_cost_stats 透传。
 */

#include "geometry_predicates.h"

#include <float.h>
#include <math.h>

/* 坐标以 2^-1074 为单位转换为精确整数。最大坐标 2^52 对应 1127 位；
 * 中点双倍差最多 1128 位，行列式绝对值最多 2255 位。
 * 72 个 32 位字提供 2304 位容量，不依赖宿主字节序。 */
#define PF_EXACT_LIMB_COUNT 72u

typedef struct exact_integer
{
    uint32_t limbs[PF_EXACT_LIMB_COUNT];
    size_t limb_count;
    int sign;
} exact_integer;

/* 零值：limb_count 为 0 即表示 0，符号位另由 sign 表示。 */
static exact_integer exact_zero(void)
{
    const exact_integer zero = {{0}, 0, 0};
    return zero;
}

/* 去掉高位零字；数值归零时把符号一并归零，保持"零无符号"的不变式。 */
static void trim(exact_integer *value)
{
    while (value->limb_count != 0 && value->limbs[value->limb_count - 1] == 0)
    {
        --value->limb_count;
    }
    if (value->limb_count == 0)
    {
        value->sign = 0;
    }
}

/*
 * 把 binary64 无损转换成以 2^-1074 为单位的定长整数。
 *
 * 尾数按位展开到 32 位字数组，非正规数先右移尾数再落位；整个过程不依赖
 * FPU 舍入模式，因此与 /fp:strict 之外的编译选项也保持一致。
 */
static exact_integer exact_from_double(double value)
{
    exact_integer result = exact_zero();
    int exponent;
    if (value == 0.0)
    {
        return result;
    }
    result.sign = value < 0.0 ? -1 : 1;
    uint64_t mantissa = (uint64_t)ldexp(frexp(fabs(value), &exponent), 53);
    exponent += 1021;
    if (exponent < 0)
    {
        // 非正规数的有效尾数在此处右移，移位范围为 1..52。
        mantissa >>= (unsigned)(-exponent);
        exponent = 0;
    }
    const unsigned shift = (unsigned)exponent;
    for (unsigned bit_index = 0; bit_index < 53u; ++bit_index)
    {
        if ((mantissa >> bit_index) & UINT64_C(1))
        {
            const unsigned bit_position = shift + bit_index;
            const size_t limb_index = bit_position / 32u;
            result.limbs[limb_index] |= UINT32_C(1) << (bit_position % 32u);
            if (result.limb_count <= limb_index)
            {
                result.limb_count = limb_index + 1u;
            }
        }
    }
    return result;
}

/* 只比较绝对值大小，符号由调用者决定。 */
static int compare_magnitude(const exact_integer *left, const exact_integer *right)
{
    if (left->limb_count != right->limb_count)
    {
        return left->limb_count > right->limb_count ? 1 : -1;
    }
    for (size_t remaining = left->limb_count; remaining > 0; --remaining)
    {
        const size_t limb_index = remaining - 1u;
        if (left->limbs[limb_index] != right->limbs[limb_index])
        {
            return left->limbs[limb_index] > right->limbs[limb_index] ? 1 : -1;
        }
    }
    return 0;
}

/* 同号相加、异号相减；结果容量由 72 个字保证不会溢出。 */
static exact_integer exact_add(exact_integer left, exact_integer right)
{
    exact_integer result = exact_zero();
    if (left.sign == 0)
    {
        return right;
    }
    if (right.sign == 0)
    {
        return left;
    }
    uint64_t carry = 0;
    if (left.sign == right.sign)
    {
        result.limb_count = left.limb_count > right.limb_count ? left.limb_count : right.limb_count;
        result.sign = left.sign;
        for (size_t limb_index = 0; limb_index < result.limb_count; ++limb_index)
        {
            const uint64_t sum = (uint64_t)left.limbs[limb_index] + right.limbs[limb_index] + carry;
            result.limbs[limb_index] = (uint32_t)sum;
            carry = sum >> 32;
        }
        if (carry != 0)
        {
            result.limbs[result.limb_count] = (uint32_t)carry;
            ++result.limb_count;
        }
        return result;
    }
    const int magnitude_order = compare_magnitude(&left, &right);
    if (magnitude_order == 0)
    {
        return result;
    }
    if (magnitude_order < 0)
    {
        const exact_integer swap = left;
        left = right;
        right = swap;
    }
    result.limb_count = left.limb_count;
    result.sign = left.sign;
    for (size_t limb_index = 0; limb_index < result.limb_count; ++limb_index)
    {
        const uint64_t amount = (uint64_t)right.limbs[limb_index] + carry;
        const uint64_t left_limb = left.limbs[limb_index];
        // 无符号模 2^32 取低字，借位单独保存。
        result.limbs[limb_index] = (uint32_t)(left_limb - amount);
        carry = left_limb < amount ? 1u : 0u;
    }
    trim(&result);
    return result;
}

/* 精确减法：把右操作数取反后复用加法。 */
static exact_integer exact_subtract(exact_integer left, exact_integer right)
{
    right.sign = -right.sign;
    return exact_add(left, right);
}

/* 32 位字长乘法；被乘数与乘数的位数之和仍落在 72 字容量内。 */
static exact_integer exact_multiply(exact_integer left, exact_integer right)
{
    exact_integer result = exact_zero();
    if (left.sign == 0 || right.sign == 0)
    {
        return result;
    }
    result.sign = left.sign * right.sign;
    result.limb_count = left.limb_count + right.limb_count;
    for (size_t left_index = 0; left_index < left.limb_count; ++left_index)
    {
        if (left.limbs[left_index] == 0)
        {
            continue;
        }
        uint64_t carry = 0;
        for (size_t right_index = 0; right_index < right.limb_count; ++right_index)
        {
            const size_t limb_index = left_index + right_index;
            // (2^32-1)^2 + 2*(2^32-1) = 2^64-1，累加不会溢出。
            const uint64_t sum = (uint64_t)left.limbs[left_index] * right.limbs[right_index] +
                                 result.limbs[limb_index] + carry;
            result.limbs[limb_index] = (uint32_t)sum;
            carry = sum >> 32;
        }
        result.limbs[left_index + right.limb_count] = (uint32_t)carry;
    }
    trim(&result);
    return result;
}


/* 比较精确中点与坐标，不先舍入中点。 */
int pf_compare_midpoint(double first, double second, double coordinate)
{
    if (first == second)
    {
        return pf_compare_double(first, coordinate);
    }
    if (first >= coordinate && second >= coordinate)
    {
        return 1;
    }
    if (first <= coordinate && second <= coordinate)
    {
        return -1;
    }
    const exact_integer sum = exact_add(exact_from_double(first), exact_from_double(second));
    const exact_integer scaled_coordinate = exact_from_double(coordinate);
    return exact_subtract(sum, exact_add(scaled_coordinate, scaled_coordinate)).sign;
}

/* TwoSum 的残差为零且除二可逆时，中点可精确表示。
 * 前提：binary64 最近舍入、逐步下溢、每一步按 double 舍入、无表达式重排。 */
bool pf_exact_midpoint(double first, double second, double *midpoint)
{
    const double sum = first + second;
    const double virtual_second = sum - first;
    const double residual = (first - (sum - virtual_second)) + (second - virtual_second);
    *midpoint = sum * 0.5;
    return residual == 0.0 && (*midpoint) * 2.0 == sum;
}

/* 非零乘积必须为正规数，零乘积只在至少一个因子为零时接受。 */
static bool normal_product(double left, double right, double product)
{
    return fabs(product) >= DBL_MIN || left == 0.0 || right == 0.0;
}

/*
 * 方向判定（含精确中点版本）。
 *
 * 判定顺序：水平/垂直退化用一次坐标比较直接给出结果；正常情况先尝试
 * 精确可表示的中点，再用绝对误差界筛选；落在界内或乘积非正规时回退到
 * 精确整数行列式，保证结论与数学定义一致。
 *
 * @return 正数表示采样点在边的左侧，负数表示右侧，0 表示共线。
 */
int pf_orientation_midpoint(pf_point start_point, pf_point end_point,
                                pf_point first_sample, pf_point second_sample, pf_cost_stats *stats)
{
    PF_STATS_ADD(stats, orientation_calls, 1);
    if (start_point.x == end_point.x)
    {
        return -pf_compare_double(end_point.y, start_point.y) *
               pf_compare_midpoint(first_sample.x, second_sample.x, start_point.x);
    }
    if (start_point.y == end_point.y)
    {
        return pf_compare_double(end_point.x, start_point.x) *
               pf_compare_midpoint(first_sample.y, second_sample.y, start_point.y);
    }
    if (first_sample.x != second_sample.x || first_sample.y != second_sample.y)
    {
        pf_point midpoint;
        if (pf_exact_midpoint(first_sample.x, second_sample.x, &midpoint.x) &&
            pf_exact_midpoint(first_sample.y, second_sample.y, &midpoint.y))
        {
            first_sample = midpoint;
            second_sample = midpoint;
        }
    }
    if (first_sample.x == second_sample.x && first_sample.y == second_sample.y)
    {
        const double edge_delta_x = end_point.x - start_point.x;
        const double edge_delta_y = end_point.y - start_point.y;
        const double sample_delta_x = first_sample.x - start_point.x;
        const double sample_delta_y = first_sample.y - start_point.y;
        const double product_left = edge_delta_x * sample_delta_y;
        const double product_right = edge_delta_y * sample_delta_x;
        const double determinant = product_left - product_right;
        const double max_product = fmax(fabs(product_left), fabs(product_right));
        // 非正规差值在 binary64 格点上精确；非正规乘积/行列式回退。
        // 正规路径的绝对误差小于 16*DBL_EPSILON*max_product（见 P1-3 推导）。
        if (normal_product(edge_delta_x, sample_delta_y, product_left) &&
            normal_product(edge_delta_y, sample_delta_x, product_right) &&
            fabs(determinant) >= DBL_MIN && fabs(determinant) > 16.0 * DBL_EPSILON * max_product)
        {
            return determinant > 0.0 ? 1 : -1;
        }
    }
    PF_STATS_ADD(stats, exact_fallbacks, 1);
    const exact_integer start_x = exact_from_double(start_point.x);
    const exact_integer start_y = exact_from_double(start_point.y);
    const exact_integer edge_x = exact_subtract(exact_from_double(end_point.x), start_x);
    const exact_integer edge_y = exact_subtract(exact_from_double(end_point.y), start_y);
    const exact_integer sample_x = exact_subtract(
        exact_add(exact_from_double(first_sample.x), exact_from_double(second_sample.x)), exact_add(start_x, start_x));
    const exact_integer sample_y = exact_subtract(
        exact_add(exact_from_double(first_sample.y), exact_from_double(second_sample.y)), exact_add(start_y, start_y));
    return exact_subtract(exact_multiply(edge_x, sample_y), exact_multiply(edge_y, sample_x)).sign;
}

/* 单点方向判定：两个采样点相同，直接复用中点版本。 */
int pf_orientation(pf_point start_point, pf_point end_point, pf_point sample)
{
    return pf_orientation_midpoint(start_point, end_point, sample, sample, NULL);
}

#if POLYGON_FILL_ENABLE_COST_STATS
/* 带成本计数的方向判定，仅在 POLYGON_FILL_ENABLE_COST_STATS 构建中启用。 */
int pf_orientation_counted(pf_point start_point, pf_point end_point, pf_point sample, pf_cost_stats *stats)
{
    return pf_orientation_midpoint(start_point, end_point, sample, sample, stats);
}
#endif
