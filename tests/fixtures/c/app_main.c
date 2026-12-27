/* A program that uses arith.c, to show the transplant needs no change to callers. */
#include <stdint.h>
#include <stdio.h>

int max32(int a, int b);
int dist32(int a, int b);
uint32_t addu32(uint32_t a, uint32_t b);
int sq_plus_one(int x);

int main(void) {
    printf("%d %d %u %d\n", max32(3, 9), dist32(-4, 6), addu32(4294967295u, 2u), sq_plus_one(7));
    return 0;
}
