#ifndef RC3DS_CTR_CONSOLE_H
#define RC3DS_CTR_CONSOLE_H

#include <stddef.h>
#include <stdint.h>

/* The title id of the running application. */
uint64_t rc3ds_own_title_id(void);

/* The user name set in System Settings, as UTF-8; returns its length. Needs cfg:u. */
size_t rc3ds_console_name(uint8_t *out, size_t capacity);

#endif
