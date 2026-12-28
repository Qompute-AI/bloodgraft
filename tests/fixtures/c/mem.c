/* Fixture for pointers, structs, globals and I/O. Each function exercises one shape. */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

struct point { int x; int y; };

typedef struct {
    struct point lo;
    struct point hi;
    uint8_t tag[4];
    int64_t area;
} box_t;

int counter = 0;
static uint32_t hist[8];
static const uint8_t HEX[16] = {'0', '1', '2', '3', '4', '5', '6', '7',
                                '8', '9', 'a', 'b', 'c', 'd', 'e', 'f'};

/* buffer in, with a length parameter */
size_t count_byte(const uint8_t *buf, size_t len, uint8_t c) {
    size_t n = 0;
    for (size_t i = 0; i < len; i++) {
        if (buf[i] == c) n++;
    }
    return n;
}

/* buffer out, void */
void fill(uint8_t *out, size_t n, uint8_t v) {
    for (size_t i = 0; i < n; i++) out[i] = v;
}

/* buffer in and out, sharing one length */
void add_into(int32_t *dst, const int32_t *src, size_t n) {
    for (size_t i = 0; i < n; i++) dst[i] = dst[i] + src[i];
}

/* NUL-terminated string */
size_t my_strlen(const char *s) {
    size_t n = 0;
    while (s[n] != '\0') n++;
    return n;
}

/* string parsing with an early exit */
int parse_uint(const char *s) {
    int v = 0;
    size_t i = 0;
    while (s[i] >= '0' && s[i] <= '9') {
        if (v > 100000000) return -1;
        v = v * 10 + (s[i] - '0');
        i++;
    }
    return v;
}

/* structs by value */
int manhattan(struct point a, struct point b) {
    int dx = a.x - b.x;
    int dy = a.y - b.y;
    if (dx < 0) dx = -dx;
    if (dy < 0) dy = -dy;
    return dx + dy;
}

/* struct returned by value */
struct point midpoint(struct point a, struct point b) {
    struct point m;
    m.x = a.x / 2 + b.x / 2;
    m.y = a.y / 2 + b.y / 2;
    return m;
}

/* const struct pointer, nested fields */
int64_t box_area(const box_t *b) {
    return (int64_t)(b->hi.x - b->lo.x) * (int64_t)(b->hi.y - b->lo.y);
}

/* mutable struct pointer, calls a port */
void box_grow(box_t *b, int d) {
    b->lo.x -= d;
    b->lo.y -= d;
    b->hi.x += d;
    b->hi.y += d;
    b->tag[0] = 'g';
    b->area = box_area(b);
}

/* single-element out parameters */
void divmod(int a, int b, int *q, int *r) {
    *q = a / b;
    *r = a % b;
}

/* mutable globals */
int tick(void) {
    counter++;
    return counter;
}

void record(uint32_t v) {
    hist[v % 8]++;
    counter += 1;
}

/* a constant lookup table, and a fixed-size out buffer (constant indices only) */
void to_hex(uint8_t b, char *out) {
    out[0] = HEX[b >> 4];
    out[1] = HEX[b & 15];
}

/* output */
void print_point(struct point p) {
    printf("(%d, %d)\n", p.x, p.y);
}

void report(const char *name, int v) {
    printf("%s=%5d|%-4x|%02X\n", name, v, (unsigned)v & 0xffu, (unsigned)v & 0xffu);
}

int warn(int code) {
    fprintf(stderr, "warning %d\n", code);
    puts("done");
    return code;
}

/* input */
int echo_upper(void) {
    int c = getchar();
    if (c >= 'a' && c <= 'z') c = c - 32;
    if (c != EOF) putchar(c);
    return c;
}

/* blocked */
int *identity_ptr(int *p) { return p; }

int read_file(FILE *f) { return fgetc(f); }

int sum_unknown(const int *p) {
    int s = 0;
    for (int i = 0; p[i] != 0; i++) s += p[i];
    return s;
}

/* defensive NULL checks, as real code writes them */
int same_point(const struct point *a, const struct point *b) {
    if (a == NULL || b == NULL) {
        return -1;
    }
    if (!a) return -2;
    return a->x == b->x && a->y == b->y;
}

/* a shift count of another integer type */
uint64_t load_be(const uint8_t *p, size_t n) {
    uint64_t v = 0;
    for (int i = 0; i < 8 && (size_t)i < n; i++) {
        v = (v << 8) | p[i];
    }
    return v;
}
