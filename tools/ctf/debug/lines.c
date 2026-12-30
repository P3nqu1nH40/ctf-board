/* Count a final unterminated line too. */
#include <stdio.h>

static void report(int bytes, int lines, int last) {
    int trailing = 0;
    if (bytes && last != '\n') /* break:report */
        trailing = 1;
    printf("bytes=%d lines=%d\n", bytes, lines + trailing);
}

int main(void) {
    int c = 0, bytes = 0, lines = 0, last = EOF;
    while ((c = getchar()) != EOF) { /* break:main */
        ++bytes;
        if (c == '\n')
            ++lines;
        last = c;
    }
    report(bytes, lines, last);
    return 0;
}
