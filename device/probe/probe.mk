# Links the rc3ds probe into a game built from the devkitPro 3DS template.
# Include it at the end of the game's Makefile, outside the BUILD branch:
#
#   include path/to/device/probe/probe.mk
#
# The library is built with the game, and the game relinks when it changes.
# The game's source does not change, unless it tells the probe more through
# rc3ds_game.h, which this puts on the include path with RC3DS_PROBE defined.
#
# The game is compiled so that rc3ds reload can replace its functions one by one while
# it runs. RC3DS_RELOAD := no before the include leaves the compiler free to merge them.
RC3DS_RELOAD        ?= yes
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
           -Wl,--wrap=__libctru_exit,--wrap=main,--wrap=exit \
           -Wl,--wrap=svcGetSystemTick,--wrap=threadCreate,--wrap=linearAlloc \
           -Wl,--wrap=linearMemAlign,--wrap=C3D_Init,--wrap=aptHook,--wrap=poll \
           -Wl,--wrap=__alloc_handle,--wrap=__get_handle,--wrap=__release_handle \
           -Wl,--wrap=_close_r,--wrap=C3D_FrameBegin,--wrap=C3D_FrameSync \
           -Wl,--wrap=ndspInit,--wrap=ndspChnReset,--wrap=ndspChnWaveBufClear \
           -Wl,--wrap=ndspChnWaveBufAdd,--wrap=gspInit,--wrap=svcCreateEvent \
           -Wl,--wrap=svcMapMemoryBlock \
           -Wl,--wrap=gspPresentBuffer
# Tells the builds of a game apart, so that the host need not read all of its constants.
LDFLAGS += -Wl,--build-id=sha1

ifeq ($(RC3DS_RELOAD),yes)
RC3DS_RELOAD_FLAGS := -fno-inline-functions-called-once -fno-section-anchors \
                      -ffunction-sections -fdata-sections
CFLAGS   += $(RC3DS_RELOAD_FLAGS) -flive-patching=inline-only-static
# The methods that C++ headers define are not static. Kept as calls, they made a loop over
# 300 objects take 2.8 times as long. -fuse-cxa-atexit tells the game's static objects from
# those of its libraries.
CXXFLAGS += $(RC3DS_RELOAD_FLAGS) -flive-patching=inline-clone -fno-ipa-cp \
            -fno-ipa-cp-clone -fno-ipa-sra -fno-partial-inlining -fuse-cxa-atexit
LDFLAGS  += -Wl,--defsym=__rc3ds_reload__=1
endif

# The library's own Makefile decides whether it is out of date; its recipe here also
# keeps devkitPro's generic %.a rule away from it.
ifeq ($(BUILD),$(notdir $(CURDIR)))
.PHONY: rc3ds-probe-library
rc3ds-probe-library: ;
$(RC3DS_PROBE_LIBRARY): rc3ds-probe-library
	@$(MAKE) --no-print-directory -C $(RC3DS_PROBE)/ctr VPATH=
$(OUTPUT).elf: $(RC3DS_PROBE_LIBRARY)
endif
