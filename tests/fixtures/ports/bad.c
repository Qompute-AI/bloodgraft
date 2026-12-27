/* A deliberately wrong port: right most of the time, wrong when b >= a. */
#include <stdint.h>

int32_t blood_last_trap_code(void) { return 0; }

int32_t cm_max32(int32_t a, int32_t b) { return a > b ? a : b + 1; }
