/* A port that traps on unsigned overflow, as Blood does without @overflow(wrap). */
#include <stdint.h>

static int32_t trap;
int32_t blood_last_trap_code(void) { return trap; }

uint32_t cm_addu32(uint32_t a, uint32_t b) {
    trap = 0;
    uint64_t s = (uint64_t)a + b;
    if (s > UINT32_MAX) { trap = 1; return 0; }
    return (uint32_t)s;
}
