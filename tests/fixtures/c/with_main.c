#include <stdint.h>

int triple(int x) { return x * 3; }

int main(void) { return triple(2) == 6 ? 0 : 1; }
