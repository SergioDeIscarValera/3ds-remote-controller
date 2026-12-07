CC       ?= cc
BUILD    := build/host
CORE     := ../core
LZ4      := ../third_party/lz4
WARNINGS := -Wall -Wextra -Wpedantic -Wconversion -Wshadow -Wstrict-prototypes -Werror
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all
CFLAGS   := -std=c17 -g -O1 $(WARNINGS) $(SANITIZE) -Iinclude -Igame -I$(CORE)/include -I$(CORE)/tests -I$(LZ4)

SOURCES  := $(wildcard src/*.c) $(wildcard $(CORE)/src/*.c) $(LZ4)/lz4.c
HEADERS  := $(wildcard include/rc3ds/*.h) $(wildcard game/*.h) $(wildcard $(CORE)/include/rc3ds/*.h) $(LZ4)/lz4.h
TESTS    := $(patsubst tests/%_test.c,$(BUILD)/%_test,$(wildcard tests/*_test.c))

.PHONY: test clean

test: $(TESTS)
	@for test in $(TESTS); do echo "== $$test"; ./$$test || exit 1; done

$(BUILD)/%_test: tests/%_test.c $(SOURCES) $(HEADERS)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $< $(SOURCES) -o $@

clean:
	rm -rf build
