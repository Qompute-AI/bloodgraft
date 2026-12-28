/* Enums: unsigned when no value is negative, signed otherwise; constants inline. */
#include <stddef.h>
#include <stdint.h>

typedef enum { ST_OK = 0, ST_SHORT = 3, ST_BAD } status_t;
enum sign { NEG = -1, ZERO, POS };

typedef struct {
    status_t status;
    enum sign sign;
    int64_t value;
} result_t;

status_t check_len(size_t n) {
    if (n == 0) return ST_BAD;
    if (n < 4) return ST_SHORT;
    return ST_OK;
}

enum sign sign_of(int x) {
    return x < 0 ? NEG : (x == 0 ? ZERO : POS);
}

result_t classify(int64_t v) {
    result_t r;
    r.value = v;
    r.sign = v < 0 ? NEG : (v == 0 ? ZERO : POS);
    r.status = v > 1000 ? ST_BAD : ST_OK;
    return r;
}

int is_ok(const result_t *r) {
    return r->status == ST_OK && r->sign != NEG;
}
