/* One function depends on a symbol defined in another file; the other does not. */
#include <stdint.h>

int32_t defined_elsewhere(int32_t x);
extern int32_t table_elsewhere[4];

int32_t uses_other_file(int32_t x) { return defined_elsewhere(x) + table_elsewhere[0]; }

int32_t self_contained(int32_t a, int32_t b) { return a > b ? a - b : b - a; }
