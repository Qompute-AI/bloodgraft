/* Pointers into the middle of a buffer: `p + off`, `&p[k]`, and array fields. */
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct { uint8_t lane[4]; int32_t n; } quad_t;

static void put2(uint8_t *p, uint8_t v) { p[0] = v; p[1] = (uint8_t)(v + 1); }

static uint32_t sum(const uint8_t *p, int n) {
    uint32_t s = 0;
    for (int i = 0; i < n; i++) s += p[i];
    return s;
}

void fill_pairs(uint8_t out[8], uint8_t v) {
    for (int k = 0; k < 4; k++) put2(out + 2 * k, (uint8_t)(v + k));
}

uint32_t second_half(const uint8_t data[8]) { return sum(&data[4], 4); }

uint32_t tail_sum(const uint8_t data[16], uint8_t off) {
    off &= 15;
    return sum(data + off, 16 - off);
}

void quad_fill(quad_t *q, uint8_t v) {
    put2(q->lane, v);
    put2(q->lane + 2, (uint8_t)(v ^ 0x55));
    q->n = (int32_t)sum(q->lane, 4);
}

void copy_mid(uint8_t dst[8], const uint8_t src[8]) { memcpy(dst + 2, src + 4, 4); }

void shift_right(uint8_t buf[8]) { memmove(buf + 1, buf, 7); }

void shift_left(uint8_t buf[8]) { memmove(buf, &buf[1], 7); }

int same_halves(const uint8_t b[8]) { return memcmp(b, b + 4, 4) == 0; }

size_t rest_len(const char *s) { return s[0] ? strlen(s + 1) : 0; }

/* the offset counts bytes of a cast pointer, not elements of `w` */
uint32_t cast_bytes(const uint32_t w[4]) { return sum((const uint8_t *)w + 1, 3); }
