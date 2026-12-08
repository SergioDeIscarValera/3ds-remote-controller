#ifndef RC3DS_CHECK_H
#define RC3DS_CHECK_H

#include <stdio.h>

static int check_failures;

#define CHECK(condition)                                                                           \
    do {                                                                                           \
        if (!(condition)) {                                                                        \
            fprintf(stderr, "%s:%d: check failed: %s\n", __FILE__, __LINE__, #condition);          \
            check_failures++;                                                                      \
        }                                                                                          \
    } while (0)

#define RUN(test)                                                                                  \
    do {                                                                                           \
        int failures_before = check_failures;                                                      \
        test();                                                                                    \
        printf("%s %s\n", check_failures == failures_before ? "ok  " : "FAIL", #test);             \
    } while (0)

#endif
