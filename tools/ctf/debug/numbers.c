/* A small, locally built program for checking numeric input in GDB. */
#include <stdio.h>
#include <limits.h>

static void summarize(int count, long long total) {
    double mean = 0;
    if (count > 0) /* break:summarize */
        mean = (double)total / count;
    printf("count=%d total=%lld mean=%.6f\n", count, total, mean);
}

int main(void) {
    int count = 0;
    long long total = 0;
    long long value = 0;
    while (scanf("%lld", &value) == 1) { /* break:main */
        if ((value > 0 && total > LLONG_MAX - value) ||
            (value < 0 && total < LLONG_MIN - value)) {
            fputs("total out of range\n", stderr);
            return 1;
        }
        total += value;
        ++count;
    }
    if (!feof(stdin) || !count) {
        fputs("expected whitespace-separated integers\n", stderr);
        return 1;
    }
    summarize(count, total);
    return 0;
}
