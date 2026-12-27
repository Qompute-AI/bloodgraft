/* A port that dies on some inputs: it must be reported, not take the checker down. */
#include <stdint.h>

int32_t blood_last_trap_code(void) { return 0; }

int32_t cm_max32(int32_t a, int32_t b) {
    if (a == 13) { volatile int *p = 0; return *p; }        /* segfault */
    if (a == 7) { for (;;) { } }                            /* never returns */
    return a > b ? a : b;
}
