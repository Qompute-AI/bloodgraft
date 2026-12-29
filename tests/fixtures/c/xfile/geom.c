/* Functions that main.c calls across the file boundary. */
#include "geom.h"

static int32_t calls_seen;

static int32_t lib_abs(int32_t v) { return v < 0 ? -v : v; }

int32_t lib_scale(int32_t v, int32_t k) { return (v % 1000) * (k % 1000); }

int32_t lib_manhattan(point_t a, point_t b) {
    return lib_abs(a.x % 10000 - b.x % 10000) + lib_abs(a.y % 10000 - b.y % 10000);
}

int32_t lib_sum(const int32_t *v, int n) {
    int32_t s = 0;
    for (int i = 0; i < n; i++) s += v[i] % 1000;
    return s;
}

/* uses this file's global state: not importable */
int32_t lib_count(void) { return ++calls_seen; }

/* a static helper whose name main.c also uses */
static int32_t clash(int32_t v) { return v ^ 1; }
int32_t shared_name(int32_t v) { return clash(v); }

/* calls something no linked file defines */
extern int32_t nowhere(int32_t);
int32_t lib_unported(int32_t v) { return nowhere(v); }

int main(void) { return lib_scale(2, 3) == 6 ? 0 : 1; }
