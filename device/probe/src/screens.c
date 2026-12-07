#include "rc3ds/screens.h"

uint32_t rc3ds_pixel_size(uint8_t format)
{
    switch (format) {
    case RC3DS_PIXEL_FORMAT_RGBA8:
        return 4;
    case RC3DS_PIXEL_FORMAT_BGR8:
        return 3;
    case RC3DS_PIXEL_FORMAT_RGB565:
    case RC3DS_PIXEL_FORMAT_RGB5A1:
    case RC3DS_PIXEL_FORMAT_RGBA4:
        return 2;
    default:
        return 0;
    }
}

size_t rc3ds_top_screen_size(const rc3ds_screenshot_response *layout)
{
    return (size_t)layout->top_width * layout->height * rc3ds_pixel_size(layout->top_format);
}
