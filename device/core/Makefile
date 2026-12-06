CC       ?= cc
BUILD    := build/host
WARNINGS := -Wall -Wextra -Wpedantic -Wconversion -Wshadow -Wstrict-prototypes -Werror
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all
CFLAGS   := -std=c17 -g -O1 $(WARNINGS) $(SANITIZE) -Iinclude

SOURCES  := $(wildcard src/*.c)
TESTS    := $(patsubst tests/%_test.c,$(BUILD)/%_test,$(wildcard tests/*_test.c))

.PHONY: test clean

test: $(TESTS)
	@for test in $(TESTS); do echo "== $$test"; ./$$test || exit 1; done

$(BUILD)/%_test: tests/%_test.c tests/check.h $(SOURCES) $(wildcard include/rc3ds/*.h)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $< $(SOURCES) -o $@

clean:
	rm -rf build
