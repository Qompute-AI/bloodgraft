/* Side effects inside expressions, and locals whose types appear in no signature. */
#include <stddef.h>
#include <stdint.h>

typedef enum { MODE_A = 0, MODE_B = 1, MODE_C = 2 } mode_t2;
typedef struct { int lo; int hi; } span_t;

/* out[o++] = ...: a postfix update in an index */
size_t run_lengths(const uint8_t *in, size_t n, uint8_t *out, size_t cap) {
    size_t o = 0;
    size_t i = 0;
    while (i < n && o < cap) {
        uint8_t v = in[i];
        size_t run = 1;
        while (i + run < n && in[i + run] == v && run < 255) run++;
        out[o++] = (uint8_t)run;
        i += run;
    }
    return o;
}

/* a prefix and a postfix update in one statement, on different variables */
void reverse(uint8_t *buf, size_t n) {
    size_t i = 0, j = n;
    while (i + 1 < j) {
        uint8_t t = buf[i];
        buf[i++] = buf[--j];
        buf[j] = t;
    }
}

/* the same variable twice in one statement: left to a model */
int twice(int x) {
    int k = x;
    int r = k++ + k;
    return r;
}

/* a struct only locals use */
int widest(const int *lo, const int *hi, size_t n) {
    span_t best = {0, 0};
    for (size_t i = 0; i < n; i++) {
        span_t s = {lo[i], hi[i]};
        if (s.hi - s.lo > best.hi - best.lo) best = s;
    }
    return best.hi - best.lo;
}

/* an array of an enum */
int count_modes(const uint8_t *v, size_t n) {
    mode_t2 seen[3] = {MODE_A, MODE_A, MODE_A};
    int distinct = 0;
    for (size_t i = 0; i < n; i++) {
        unsigned m = v[i] % 3u;
        if (seen[m] == MODE_A) {
            seen[m] = (mode_t2)(m + 1u);
            distinct++;
        }
    }
    return distinct;
}
