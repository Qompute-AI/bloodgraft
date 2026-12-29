/* libc memory and string calls, and the libm calls whose results are exact. */
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

struct pair { int a; int b; };

void clear_to(uint8_t *buf, size_t n) { memset(buf, 0xAB, n); }
void zero_words(uint32_t *w, size_t n) { memset(w, 0, n * sizeof *w); }
void copy_bytes(uint8_t *dst, const uint8_t *src, size_t n) { memcpy(dst, src, n); }
void copy_words(uint32_t *dst, const uint32_t *src, size_t n) {
    memcpy(dst, src, n * sizeof(uint32_t));
}
void reset_pair(struct pair *p) { memset(p, 0, sizeof *p); }
void copy_pair(struct pair *dst, const struct pair *src) { memcpy(dst, src, sizeof *dst); }

int same_bytes(const uint8_t *a, const uint8_t *b, size_t n) { return memcmp(a, b, n) == 0; }
int raw_memcmp(const uint8_t *a, const uint8_t *b, size_t n) { return memcmp(a, b, n); }
int order(const char *a, const char *b) {
    int c = strcmp(a, b);
    return c < 0 ? -1 : (c > 0 ? 1 : 0);
}
int raw_strcmp(const char *a, const char *b) { return strcmp(a, b); }
size_t length(const char *s) { return strlen(s); }
int same_prefix(const char *a, const char *b, size_t n) { return strncmp(a, b, n) == 0; }

/* local arrays are sized by sizeof */
void through_local(uint8_t out[4], uint8_t v) {
    uint8_t t[4];
    memset(t, v, sizeof t);
    t[1] = (uint8_t)(v + 1);
    memcpy(out, t, sizeof t);
}

/* exact floating point */
double hypot2(double a, double b) { return sqrt(a * a + b * b); }
float abs_f(float x) { return fabsf(x); }
double rounds(double x) { return floor(x) + ceil(x) + trunc(x) + fabs(x); }
int is_fin(float x) { return isfinite(x); }
int is_odd_float(double x) { return isnan(x) || isinf(x); }
/* what glibc's math.h expands isfinite, isnan and isinf to */
int fin_builtin(float x) { return __builtin_isfinite(x); }
int nan_builtin(double x) { return __builtin_isnan(x); }
int inf_sign(double x) { return __builtin_isinf_sign(x); }
int inf_sign_f(float x) { return __builtin_isinf_sign(x * 2.0f); }
