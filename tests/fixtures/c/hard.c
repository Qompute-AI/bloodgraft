/* Functions the rule drafter cannot translate, to exercise a model in the loop. */
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

/* pointer arithmetic over a string */
size_t count_words(const char *s) {
    size_t n = 0;
    int in_word = 0;
    for (; *s; s++) {
        if (*s == ' ' || *s == '\t' || *s == '\n') {
            in_word = 0;
        } else if (!in_word) {
            in_word = 1;
            n++;
        }
    }
    return n;
}

/* switch with fallthrough groups */
int vowel_class(char c) {
    switch (c) {
    case 'a': case 'e': case 'i': case 'o': case 'u':
        return 1;
    case 'y':
        return 2;
    default:
        return 0;
    }
}

/* assignment inside a loop condition, reading stdin */
int count_lines(void) {
    int c, n = 0;
    while ((c = getchar()) != EOF) {
        if (c == '\n') n++;
    }
    return n;
}

/* side effects inside indices */
void reverse(uint8_t *buf, size_t n) {
    size_t i = 0, j = n;
    while (i + 1 < j) {
        uint8_t t = buf[i];
        buf[i++] = buf[--j];
        buf[j] = t;
    }
}
