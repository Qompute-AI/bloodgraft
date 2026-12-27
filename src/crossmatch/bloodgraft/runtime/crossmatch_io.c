/* Crossmatch I/O shim, compiled into every port package (Ffi.common.c_sources).
 *
 * Ports reach stdio only through `extern service CIo` (crossmatch_io.blood), which binds to
 * cmio_write and cmio_read_byte below. In a program these go to the process's own stdio,
 * so output from Blood ports and from C code stays in order. While Crossmatch checks a
 * port it turns on capture mode: writes are collected per stream and reads come from a
 * given buffer.
 */
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    uint8_t *p;
    size_t n, cap;
} cmio_buf;

static int cmio_capturing;
static cmio_buf cmio_out[3];
static uint8_t *cmio_in;
static size_t cmio_in_n, cmio_in_at;

static int cmio_push(cmio_buf *b, const uint8_t *p, size_t n) {
    if (b->n + n > b->cap) {
        size_t cap = b->cap ? b->cap : 256;
        while (cap < b->n + n) cap *= 2;
        uint8_t *q = realloc(b->p, cap);
        if (!q) return -1;
        b->p = q;
        b->cap = cap;
    }
    if (n) memcpy(b->p + b->n, p, n);
    b->n += n;
    return 0;
}

int64_t cmio_write(int32_t fd, const uint8_t *p, size_t n) {
    if (fd != 1 && fd != 2) return -1;
    if (cmio_capturing) return cmio_push(&cmio_out[fd], p, n) == 0 ? (int64_t)n : -1;
    return (int64_t)fwrite(p, 1, n, fd == 2 ? stderr : stdout);
}

int32_t cmio_read_byte(void) {
    if (cmio_capturing) return cmio_in_at < cmio_in_n ? cmio_in[cmio_in_at++] : -1;
    return getchar();
}

void cmio_begin(const uint8_t *in, size_t n) {
    for (int i = 1; i <= 2; i++) cmio_out[i].n = 0;
    free(cmio_in);
    cmio_in = n ? malloc(n) : NULL;
    if (n && cmio_in) memcpy(cmio_in, in, n);
    cmio_in_n = cmio_in ? n : 0;
    cmio_in_at = 0;
    cmio_capturing = 1;
}

uint64_t cmio_len(int32_t fd) { return (fd == 1 || fd == 2) ? cmio_out[fd].n : 0; }

uint64_t cmio_take(int32_t fd, uint8_t *dst, size_t cap) {
    if (fd != 1 && fd != 2) return 0;
    size_t n = cmio_out[fd].n < cap ? cmio_out[fd].n : cap;
    if (n) memcpy(dst, cmio_out[fd].p, n);
    return n;
}

void cmio_end(void) { cmio_capturing = 0; }
