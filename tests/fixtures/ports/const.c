/* A port of a function whose C answer never varies. Matching it proves nothing. */
#include <stdint.h>

int32_t blood_last_trap_code(void) { return 0; }

uint32_t cm_always_seven(uint32_t x) { (void)x; return 7; }
