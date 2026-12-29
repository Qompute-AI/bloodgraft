/* Calls functions defined in geom.c. */
#include "geom.h"

int32_t scaled_twice(int32_t v) { return lib_scale(lib_scale(v, 3), 2); }

int32_t distance_from_origin(point_t p) {
    point_t o = {0, 0};
    return lib_manhattan(p, o);
}

int32_t total(const int32_t *v, int n) { return lib_sum(v, n) + 1; }

int32_t counted(void) { return lib_count(); }

int32_t clash(int32_t v) { return shared_name(v) + 1; }

int32_t not_found(int32_t v) { return lib_unported(v); }

int main(void) { return scaled_twice(1) == 18 ? 0 : 1; }
