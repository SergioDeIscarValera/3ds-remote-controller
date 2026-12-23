CC       ?= cc
BUILD    := build/host
CORE     := ../core
LZ4      := ../third_party/lz4
SCREENS  := ../screens
FILES    := ../files
MONOCYPHER := ../third_party/monocypher
WARNINGS := -Wall -Wextra -Wpedantic -Wconversion -Wshadow -Wstrict-prototypes -Werror
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all
CFLAGS   := -std=c17 -g -O1 $(WARNINGS) $(SANITIZE) -Iinclude -Igame -I$(CORE)/include -I$(CORE)/tests -I$(SCREENS)/include -I$(LZ4) \
            -I$(FILES)/include -I$(MONOCYPHER)
# Vendored code is compiled unchanged, without -Wconversion, which it does not pass.
VENDOR_CFLAGS := -std=c17 -g -O1 -Wall -Wextra -Wpedantic -Werror $(SANITIZE)
VENDORED := $(BUILD)/monocypher.o

SOURCES  := $(wildcard src/*.c) $(wildcard $(SCREENS)/src/*.c) $(wildcard $(FILES)/src/*.c) \
            $(wildcard $(CORE)/src/*.c) $(LZ4)/lz4.c
HEADERS  := $(wildcard include/rc3ds/*.h) $(wildcard game/*.h) $(wildcard $(SCREENS)/include/rc3ds/*.h) \
            $(wildcard $(FILES)/include/rc3ds/*.h) $(wildcard $(CORE)/include/rc3ds/*.h) $(LZ4)/lz4.h
TESTS    := $(patsubst tests/%_test.c,$(BUILD)/%_test,$(wildcard tests/*_test.c))

.PHONY: test clean

test: $(TESTS)
	@for test in $(TESTS); do echo "== $$test"; ./$$test || exit 1; done

$(BUILD)/%_test: tests/%_test.c $(SOURCES) $(HEADERS) $(VENDORED)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $< $(SOURCES) $(VENDORED) -o $@

$(VENDORED): $(MONOCYPHER)/monocypher.c $(MONOCYPHER)/monocypher.h
	@mkdir -p $(BUILD)
	$(CC) $(VENDOR_CFLAGS) -c $< -o $@

clean:
	rm -rf build
