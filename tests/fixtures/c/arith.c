/* Fixture for Crossmatch tests. Every function documents what it is for. */
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stddef.h>

int g_counter = 0;
static const int LIMIT = 10;

/* portable: signed arithmetic, overflow is UB */
int add32(int a, int b) { return a + b; }

/* portable: unsigned arithmetic wraps by definition */
uint32_t addu32(uint32_t a, uint32_t b) { return a + b; }

/* portable: comparison chain */
int max32(int a, int b) { if (a > b) return a; return b; }

/* portable: ternary and unary minus */
int abs32(int a) { return a < 0 ? -a : a; }

/* portable: nested conditionals */
int clamp32(int x, int lo, int hi) {
    if (x < lo) return lo;
    if (x > hi) return hi;
    return x;
}

/* portable: bit operations */
uint32_t mix32(uint32_t a, uint32_t b) { return (a & b) | (a ^ b); }

/* portable: bool result */
bool is_even(uint32_t n) { return (n & 1u) == 0u; }

/* portable: floating point */
double madd(double a, double b) { return a * b + 1.5; }

/* portable: narrowing cast wraps */
uint8_t low_byte(uint32_t x) { return (uint8_t)x; }

/* portable but not rule-draftable: loop (needs the model) */
uint32_t gcd(uint32_t a, uint32_t b) {
    while (b != 0) { uint32_t t = a % b; a = b; b = t; }
    return a;
}

/* portable, recursive */
uint64_t fib(uint32_t n) { return n < 2 ? n : fib(n - 1) + fib(n - 2); }

/* portable: calls another portable function */
int dist32(int a, int b) { return abs32(add32(a, -b)); }

/* UB on purpose: shift count >= width */
uint32_t shl32(uint32_t a, uint32_t n) { return a << n; }

/* UB on purpose: division by zero and INT_MIN / -1 */
int div32(int a, int b) { return a / b; }

/* blocked: pointer parameter */
int first_byte(const unsigned char *p) { return p[0]; }

/* blocked: reads mutable global state */
int bump(void) { g_counter += 1; return g_counter; }

/* blocked: external call */
int say(int x) { printf("%d\n", x); return x; }

/* blocked: static local state */
int next_id(void) { static int id = 0; return ++id; }

/* blocked transitively: calls a blocked function */
int twice_bump(void) { return bump() + bump(); }

/* portable: reads a const global scalar */
int below_limit(int x) { return x < LIMIT; }

/* internal linkage */
static int helper_sq(int x) { return x * x; }
int sq_plus_one(int x) { return helper_sq(x) + 1; }
