#include "rc3ds/cache_lines.h"

#define WORD_SIZE (uint32_t)sizeof(uint32_t)
#define WORDS_AHEAD 16

/* The words of a line of the cache. An ARM11 is fastest when one instruction moves them all,
   which the compiler does not make of eight. */
#ifdef __arm__
#define LINE                                                                                       \
    register uint32_t w0 __asm__("r4"), w1 __asm__("r5"), w2 __asm__("r6"), w3 __asm__("r7"),      \
        w4 __asm__("r8"), w5 __asm__("r9"), w6 __asm__("r10"), w7 __asm__("r12")
#define LOAD(from)                                                                                 \
    __asm__("ldmia %0!, {%1, %2, %3, %4, %5, %6, %7, %8}"                                          \
            : "+r"(from), "=r"(w0), "=r"(w1), "=r"(w2), "=r"(w3), "=r"(w4), "=r"(w5), "=r"(w6),    \
              "=r"(w7)::"memory")
#define STORE(to)                                                                                  \
    __asm__ volatile("stmia %0!, {%1, %2, %3, %4, %5, %6, %7, %8}"                                 \
                     : "+r"(to)                                                                    \
                     : "r"(w0), "r"(w1), "r"(w2), "r"(w3), "r"(w4), "r"(w5), "r"(w6), "r"(w7)      \
                     : "memory")
#else
#define LINE uint32_t w0, w1, w2, w3, w4, w5, w6, w7
#define LOAD(from)                                                                                 \
    (w0 = (from)[0], w1 = (from)[1], w2 = (from)[2], w3 = (from)[3], w4 = (from)[4],               \
     w5 = (from)[5], w6 = (from)[6], w7 = (from)[7], (from) += 8)
#define STORE(to)                                                                                  \
    ((to)[0] = w0, (to)[1] = w1, (to)[2] = w2, (to)[3] = w3, (to)[4] = w4, (to)[5] = w5,           \
     (to)[6] = w6, (to)[7] = w7, (to) += 8)
#endif

/* Each word goes into both halves. Changes that cancel each other out in the first, as when
   one field grows by 8192 and the next but one shrinks by 1, still show in the second. */
#define MIX(word) (first = (word) + rotated(first, 13), second = first ^ rotated(second, 7))

static inline uint32_t rotated(uint32_t word, uint32_t bits)
{
    return word >> bits | word << (32 - bits);
}

uint64_t rc3ds_lines_digest(const void *lines, uint32_t size)
{
    const uint32_t *at = lines;
    uint32_t first = 1;
    uint32_t second = 2;
    for (const uint32_t *end = at + size / WORD_SIZE; at != end;) {
        LINE;
        __builtin_prefetch(at + WORDS_AHEAD);
        LOAD(at);
        MIX(w0);
        MIX(w1);
        MIX(w2);
        MIX(w3);
        MIX(w4);
        MIX(w5);
        MIX(w6);
        MIX(w7);
        first += rotated(second, 11);
    }
    return (uint64_t)first << 32 | second;
}

void rc3ds_lines_copy(void *to, const void *from, uint32_t size)
{
    uint32_t *into = to;
    const uint32_t *at = from;
    for (const uint32_t *end = at + size / WORD_SIZE; at != end;) {
        LINE;
        __builtin_prefetch(at + WORDS_AHEAD);
        LOAD(at);
        STORE(into);
    }
}
