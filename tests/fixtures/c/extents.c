/* Pointer parameters whose size is written in the declaration: `T name[N]`. */
#include <stddef.h>
#include <stdint.h>

#define TOKENS 8
enum { LANES = 4 };

struct lane { int a; int b; };

/* a literal size, indexed dynamically */
void fill_tokens(uint8_t out[8], uint8_t v) {
    for (unsigned i = 0; i < 8; i++) out[i] = (uint8_t)(v + i);
}

/* a macro */
uint32_t sum_tokens(const uint8_t in[TOKENS]) {
    uint32_t s = 0;
    for (unsigned i = 0; i < TOKENS; i++) s += in[i];
    return s;
}

/* an enum constant and a sizeof expression */
int dot4(const int a[LANES], const int b[sizeof(int) ]) {
    int s = 0;
    for (int i = 0; i < LANES && i < 4; i++) s += a[i] * b[i];
    return s;
}

/* structs */
int lane_sum(const struct lane ls[LANES]) {
    int s = 0;
    for (int i = 0; i < LANES; i++) s += ls[i].a + ls[i].b;
    return s;
}

/* a length parameter wins over the declared size */
size_t count_zero(const uint8_t buf[64], size_t n) {
    size_t z = 0;
    for (size_t i = 0; i < n; i++) z += buf[i] == 0;
    return z;
}

/* no size anywhere: still blocked */
int first_of(const int *p) {
    int s = 0;
    for (int i = 0; p[i] != 0; i++) s += p[i];
    return s;
}
