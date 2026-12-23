CC       ?= cc
BUILD    := build
CORE     := ../core
NET      := ../net
AGENT    := ../agent
PROBE    := ../probe
SCREENS  := ../screens
FILES    := ../files
LZ4      := ../third_party/lz4
MONOCYPHER := ../third_party/monocypher
WARNINGS := -Wall -Wextra -Wpedantic -Wconversion -Wshadow -Wstrict-prototypes -Werror
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all
CFLAGS   := -std=c17 -g -O1 $(WARNINGS) $(SANITIZE) -DRC3DS_PROBE -I$(CORE)/include -I$(NET)/include \
            -I$(AGENT)/include -I$(AGENT)/stdio -I$(PROBE)/include -I$(PROBE)/game -I$(SCREENS)/include \
            -I$(FILES)/include -I$(LZ4) -I$(MONOCYPHER)
# Vendored code is compiled unchanged, without -Wconversion, which it does not pass.
VENDOR_CFLAGS := -std=c17 -g -O1 -Wall -Wextra -Wpedantic -Werror $(SANITIZE)
VENDORED := $(BUILD)/monocypher.o

SHARED   := src/arguments.c src/test_screens.c $(wildcard $(CORE)/src/*.c) $(wildcard $(NET)/src/*.c) \
            $(wildcard $(SCREENS)/src/*.c) $(wildcard $(FILES)/src/*.c) $(LZ4)/lz4.c
AGENT_SOURCES := src/main.c src/posix_platform.c src/agent_screens.c $(wildcard $(AGENT)/src/*.c) \
                 $(wildcard $(AGENT)/stdio/*.c)
PROBE_SOURCES := src/probe_main.c src/game_memory.c src/game_recording.c src/game_trace.c src/game_stops.c $(wildcard $(PROBE)/src/*.c)
HEADERS  := $(wildcard src/*.h) $(wildcard $(CORE)/include/rc3ds/*.h) \
            $(wildcard $(NET)/include/rc3ds/*.h) $(wildcard $(AGENT)/include/rc3ds/*.h) \
            $(wildcard $(AGENT)/stdio/*.h) $(wildcard $(PROBE)/include/rc3ds/*.h) \
            $(wildcard $(PROBE)/game/*.h) $(wildcard $(SCREENS)/include/rc3ds/*.h) \
            $(wildcard $(FILES)/include/rc3ds/*.h) $(LZ4)/lz4.h

.PHONY: all clean

all: $(BUILD)/rc3ds-simulator $(BUILD)/rc3ds-probe-simulator

$(BUILD)/rc3ds-simulator: $(SHARED) $(AGENT_SOURCES) $(HEADERS) $(VENDORED)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(SHARED) $(AGENT_SOURCES) $(VENDORED) -o $@

$(VENDORED): $(MONOCYPHER)/monocypher.c $(MONOCYPHER)/monocypher.h
	@mkdir -p $(BUILD)
	$(CC) $(VENDOR_CFLAGS) -c $< -o $@

$(BUILD)/rc3ds-probe-simulator: $(SHARED) $(PROBE_SOURCES) $(HEADERS) $(VENDORED)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(SHARED) $(PROBE_SOURCES) $(VENDORED) -o $@

clean:
	rm -rf $(BUILD)
