/* A program that uses mem.c through its normal declarations. Its output must not change
 * when the functions are transplanted to Blood, and the fallbacks must keep it correct
 * where Blood would trap: NULL pointers and overlapping buffers. */
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

struct point { int x; int y; };
typedef struct {
    struct point lo;
    struct point hi;
    uint8_t tag[4];
    int64_t area;
} box_t;

extern int counter;
size_t count_byte(const uint8_t *buf, size_t len, uint8_t c);
void fill(uint8_t *out, size_t n, uint8_t v);
void add_into(int32_t *dst, const int32_t *src, size_t n);
size_t my_strlen(const char *s);
int parse_uint(const char *s);
int manhattan(struct point a, struct point b);
struct point midpoint(struct point a, struct point b);
void box_grow(box_t *b, int d);
void divmod(int a, int b, int *q, int *r);
int tick(void);
void record(uint32_t v);
void to_hex(uint8_t b, char *out);
void print_point(struct point p);
void report(const char *name, int v);
int warn(int code);

int main(void) {
    const uint8_t text[] = "banana";
    printf("count %zu\n", count_byte(text, 6, 'a'));
    uint8_t buf[5];
    fill(buf, 5, 7);
    printf("fill %u %u\n", buf[0], buf[4]);
    int32_t d[3] = {1, 2, 3}, s[3] = {10, 20, 30};
    add_into(d, s, 3);
    printf("add %d %d %d\n", d[0], d[1], d[2]);
    add_into(d, d, 3); /* overlapping: the proxy must fall back to C */
    printf("self %d %d %d\n", d[0], d[1], d[2]);
    printf("strlen %zu parse %d\n", my_strlen("hello"), parse_uint("1234x"));
    struct point a = {1, 2}, b = {-3, 7};
    struct point m = midpoint(a, b);
    printf("manhattan %d mid %d %d\n", manhattan(a, b), m.x, m.y);
    box_t box = {{0, 0}, {2, 3}, {'a', 'b', 'c', 'd'}, 0};
    box_grow(&box, 1);
    printf("box %d %d %d %d %c %lld\n", box.lo.x, box.lo.y, box.hi.x, box.hi.y, box.tag[0],
           (long long)box.area);
    int q, r;
    divmod(17, 5, &q, &r);
    printf("divmod %d %d\n", q, r);
    tick();
    tick();
    record(3);
    printf("counter %d\n", counter);
    char hex[2];
    to_hex(0xa7, hex);
    printf("hex %c%c\n", hex[0], hex[1]);
    print_point(m);
    report("v", -42);
    fflush(stdout);
    warn(3);
    printf("null %zu\n", my_strlen("") + (size_t)(count_byte(NULL, 0, 1)));
    return 0;
}
