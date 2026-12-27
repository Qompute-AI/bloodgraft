/* A hand-written stand-in for a Blood cdylib: same C ABI and trap reporting.
 * Faithful to arith.c wherever arith.c is defined.
 */
#include <stdbool.h>
#include <stdint.h>

static int32_t trap;
int32_t blood_last_trap_code(void) { return trap; }

#define ENTER() (trap = 0)

int32_t cm_add32(int32_t a, int32_t b) { ENTER(); return (int32_t)((uint32_t)a + (uint32_t)b); }
uint32_t cm_addu32(uint32_t a, uint32_t b) { ENTER(); return a + b; }
int32_t cm_max32(int32_t a, int32_t b) { ENTER(); return a > b ? a : b; }
int32_t cm_abs32(int32_t a) { ENTER(); return a < 0 ? (int32_t)(0u - (uint32_t)a) : a; }
int32_t cm_clamp32(int32_t x, int32_t lo, int32_t hi) {
    ENTER();
    if (x < lo) return lo;
    if (x > hi) return hi;
    return x;
}
uint32_t cm_mix32(uint32_t a, uint32_t b) { ENTER(); return (a & b) | (a ^ b); }
bool cm_is_even(uint32_t n) { ENTER(); return (n & 1u) == 0u; }
double cm_madd(double a, double b) { ENTER(); return a * b + 1.5; }
uint8_t cm_low_byte(uint32_t x) { ENTER(); return (uint8_t)x; }
uint32_t cm_gcd(uint32_t a, uint32_t b) {
    ENTER();
    while (b != 0) { uint32_t t = a % b; a = b; b = t; }
    return a;
}
int32_t cm_dist32(int32_t a, int32_t b) {
    ENTER();
    int32_t d = (int32_t)((uint32_t)a - (uint32_t)b);
    return d < 0 ? (int32_t)(0u - (uint32_t)d) : d;
}
uint32_t cm_shl32(uint32_t a, uint32_t n) { ENTER(); return n < 32 ? a << n : 0; }
int32_t cm_div32(int32_t a, int32_t b) {
    ENTER();
    if (b == 0 || (a == INT32_MIN && b == -1)) { trap = 2; return 0; }
    return a / b;
}
