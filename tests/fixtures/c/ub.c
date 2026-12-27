/* Undefined behavior and hazards, to exercise the oracle's sanitizers. */
#include <stdint.h>
#include <stdlib.h>

/* index out of bounds for i outside 0..3: UBSan's bounds check reports it */
int oob_local(int i) {
    int a[4] = {1, 2, 3, 4};
    return a[i];
}

/* heap overflow for i outside 0..3: only AddressSanitizer sees it, and it aborts */
int oob_heap(int i) {
    int *p = malloc(4 * sizeof *p);
    for (int k = 0; k < 4; k++) p[k] = k + 1;
    int r = p[i];
    free(p);
    return r;
}

/* never returns for n != 0 */
uint32_t spin(uint32_t n) {
    while (n) { }
    return 0;
}

/* float to int conversion is UB when the value does not fit */
int to_int(double d) { return (int)d; }

/* the answer never varies */
uint32_t always_seven(uint32_t x) { (void)x; return 7; }

/* signed negation overflows at INT_MIN */
int neg32(int a) { return -a; }
