# Links the rc3ds probe into a game built from the devkitPro 3DS template.
# Include it at the end of the game's Makefile, outside the BUILD branch:
#
#   include path/to/device/probe/probe.mk
#
# The library is built with the game, and the game relinks when it changes.
# The game's source does not change, unless it tells the probe more through
# rc3ds_game.h, which this puts on the include path with RC3DS_PROBE defined.
RC3DS_PROBE         := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
RC3DS_PROBE_LIBRARY := $(RC3DS_PROBE)/ctr/lib/librc3ds-probe.a

LIBS    := $(RC3DS_PROBE_LIBRARY) $(LIBS)
CFLAGS  += -DRC3DS_PROBE -I$(RC3DS_PROBE)/game
CXXFLAGS += -DRC3DS_PROBE -I$(RC3DS_PROBE)/game
LDFLAGS += -Wl,--wrap=aptMainLoop,--wrap=socInit,--wrap=socExit,--wrap=consoleInit \
           -Wl,--wrap=hidScanInput,--wrap=hidKeysHeld,--wrap=hidKeysDown,--wrap=hidKeysUp \
           -Wl,--wrap=hidKeysDownRepeat,--wrap=hidTouchRead,--wrap=hidCircleRead \
           -Wl,--wrap=hidSetRepeatParameters,--wrap=__assert_func,--wrap=abort \
           -Wl,--wrap=gspWaitForEvent,--wrap=gspWaitForAnyEvent,--wrap=gxCmdQueueWait \
           -Wl,--wrap=__libctru_exit

# The library's own Makefile decides whether it is out of date; its recipe here also
# keeps devkitPro's generic %.a rule away from it.
ifeq ($(BUILD),$(notdir $(CURDIR)))
.PHONY: rc3ds-probe-library
rc3ds-probe-library: ;
$(RC3DS_PROBE_LIBRARY): rc3ds-probe-library
	@$(MAKE) --no-print-directory -C $(RC3DS_PROBE)/ctr VPATH=
$(OUTPUT).elf: $(RC3DS_PROBE_LIBRARY)
endif
