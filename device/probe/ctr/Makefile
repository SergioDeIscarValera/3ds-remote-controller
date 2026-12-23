# Builds lib/librc3ds-probe.a for the 3DS. Games link it through ../probe.mk.
ifeq ($(strip $(DEVKITARM)),)
$(error "Please set DEVKITARM in your environment. export DEVKITARM=<path to>devkitARM")
endif
include $(DEVKITARM)/3ds_rules

DEVICE      := ../..
RC3DS_BUILD := $(shell git rev-list --count HEAD 2>/dev/null || echo 0)
SOURCES     := $(wildcard source/*.c) $(wildcard ../src/*.c) $(wildcard $(DEVICE)/screens/src/*.c) \
               $(wildcard $(DEVICE)/files/src/*.c) \
               $(wildcard $(DEVICE)/core/src/*.c) \
               $(wildcard $(DEVICE)/net/src/*.c) $(wildcard $(DEVICE)/ctr/src/*.c) \
               $(DEVICE)/third_party/lz4/lz4.c $(DEVICE)/third_party/monocypher/monocypher.c
OBJECTS     := $(addprefix build/,$(notdir $(SOURCES:.c=.o)))
ARCH        := -march=armv6k -mtune=mpcore -mfloat-abi=hard -mtp=soft
CFLAGS      := -g -O2 -Wall -Wextra -Werror -std=gnu17 -mword-relocations -ffunction-sections \
               -fdata-sections $(ARCH) -D__3DS__ -DRC3DS_BUILD=$(RC3DS_BUILD) \
               -I../include -I../game -I$(DEVICE)/screens/include -I$(DEVICE)/files/include \
               -I$(DEVICE)/core/include \
               -I$(DEVICE)/net/include \
               -I$(DEVICE)/ctr/include -I$(DEVICE)/third_party/lz4 \
               -I$(DEVICE)/third_party/monocypher -I$(CTRULIB)/include
LIBRARY     := lib/librc3ds-probe.a

vpath %.c $(sort $(dir $(SOURCES)))

.PHONY: all clean

all: $(LIBRARY)

$(LIBRARY): $(OBJECTS)
	@mkdir -p $(@D)
	@rm -f $@
	@$(AR) rcs $@ $^
	@echo built ... $(notdir $@)

build/%.o: %.c
	@mkdir -p $(@D)
	@echo $(notdir $<)
	@$(CC) $(CFLAGS) -MMD -MP -c $< -o $@

clean:
	rm -rf build lib

# The order of its source is the one that never waits for a word to arrive from memory.
build/cache_lines.o: CFLAGS += -fno-tree-ter -fno-schedule-insns -fno-schedule-insns2

# It runs as a function is entered, with arguments in the floating point registers, and calls
# no memcpy, which may be hooked itself.
build/trace.o: CFLAGS += -mgeneral-regs-only -fno-tree-loop-distribute-patterns

-include $(OBJECTS:.o=.d)
