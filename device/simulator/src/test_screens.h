#ifndef RC3DS_SIMULATOR_TEST_SCREENS_H
#define RC3DS_SIMULATOR_TEST_SCREENS_H

#include "rc3ds/screens.h"

/* Both screens drawn with a pattern the host tests rebuild pixel by pixel:
   on the top screen, in BGR8, red is x mod 256, green is y and blue is 0x11
   plus 0x80 for x of 256 or more; on the bottom screen, in RGB565, the
   5-bit red is x mod 32, the 6-bit green is y mod 64 and the 5-bit blue is
   x / 32. y counts from the top. With mark not NULL its low 24 bits are the first pixel of
   the bottom row of the top screen instead, blue first. */
void test_screens_show(const uint32_t *mark, rc3ds_screens_reader read, void *reader);

#endif
