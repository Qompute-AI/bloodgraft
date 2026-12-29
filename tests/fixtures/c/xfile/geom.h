#ifndef XFILE_GEOM_H
#define XFILE_GEOM_H
#include <stdint.h>

typedef struct { int32_t x, y; } point_t;

int32_t lib_scale(int32_t v, int32_t k);
int32_t lib_manhattan(point_t a, point_t b);
int32_t lib_sum(const int32_t *v, int n);
int32_t lib_count(void);
int32_t lib_unported(int32_t v);
int32_t shared_name(int32_t v);
#endif
