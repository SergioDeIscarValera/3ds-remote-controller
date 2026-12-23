#ifndef RC3DS_SCREEN_STRIPES_H
#define RC3DS_SCREEN_STRIPES_H

#include "rc3ds/screens.h"

/* Tells which parts of the screens changed from one picture to the next. Both screens lie
   side by side, the top one first, cut into stripes of whole columns. */

#define RC3DS_STRIPE_WIDTH 8u
#define RC3DS_WIDEST_SCREENS (800u + 320u)
#define RC3DS_MOST_STRIPES (RC3DS_WIDEST_SCREENS / RC3DS_STRIPE_WIDTH)
#define RC3DS_STRIPE_MASK_SIZE ((RC3DS_MOST_STRIPES + 7u) / 8u)

typedef struct {
    /* Names the last picture taken by what it shows; 0 is none. */
    uint32_t picture;
    uint64_t digests[RC3DS_MOST_STRIPES];
    rc3ds_screen top;
    rc3ds_screen bottom;
} rc3ds_screen_stripes;

/* The stripes of a picture that differ from an earlier one. */
typedef struct {
    /* One bit per stripe, the lowest of each byte first. */
    uint8_t mask[RC3DS_STRIPE_MASK_SIZE];
    uint32_t mask_size;
    uint32_t top_size;
    uint32_t bottom_size;
} rc3ds_changed_stripes;

/* Takes the next picture and copies into pixels, which has room for both screens, the stripes
   that changed since the one before, when that is the picture since, or else all of them. */
void rc3ds_screen_stripes_take(rc3ds_screen_stripes *stripes, const rc3ds_screens *shown,
                               uint32_t since, uint8_t *pixels, rc3ds_changed_stripes *changed);

#endif
