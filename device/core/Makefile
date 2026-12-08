CC       ?= cc
BUILD    := build/host
WARNINGS := -Wall -Wextra -Wpedantic -Wconversion -Wshadow -Wstrict-prototypes -Werror
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all
MONOCYPHER := ../third_party/monocypher
CFLAGS   := -std=c17 -g -O1 $(WARNINGS) $(SANITIZE) -Iinclude -I$(MONOCYPHER)
# Vendored code is compiled unchanged, without -Wconversion, which it does not pass.
VENDOR_CFLAGS := -std=c17 -g -O1 -Wall -Wextra -Wpedantic -Werror $(SANITIZE)
VENDORED := $(BUILD)/monocypher.o

SOURCES  := $(wildcard src/*.c)
TESTS    := $(patsubst tests/%_test.c,$(BUILD)/%_test,$(wildcard tests/*_test.c))

FUZZ_CC      ?= clang
FUZZ_SECONDS ?= 30
FUZZ_BUILD   := build/fuzz
FUZZ_CFLAGS  := -std=c17 -g -O1 $(WARNINGS) -fsanitize=fuzzer,address,undefined \
                -fno-sanitize-recover=all -Iinclude -I$(MONOCYPHER) -DRC3DS_FRAME_MAX_PAYLOAD=256u
FUZZ_VENDORED := $(FUZZ_BUILD)/monocypher.o
FUZZERS      := $(patsubst fuzz/%_fuzz.c,$(FUZZ_BUILD)/%_fuzz,$(wildcard fuzz/*_fuzz.c))

.PHONY: test fuzz clean

test: $(TESTS)
	@for test in $(TESTS); do echo "== $$test"; ./$$test || exit 1; done

$(BUILD)/%_test: tests/%_test.c tests/check.h $(SOURCES) $(wildcard include/rc3ds/*.h) $(VENDORED)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $< $(SOURCES) $(VENDORED) -o $@

$(VENDORED): $(MONOCYPHER)/monocypher.c $(MONOCYPHER)/monocypher.h
	@mkdir -p $(BUILD)
	$(CC) $(VENDOR_CFLAGS) -c $< -o $@

fuzz: $(FUZZERS)
	@for fuzzer in $(FUZZERS); do \
		name=$$(basename $$fuzzer _fuzz); \
		mkdir -p $(FUZZ_BUILD)/found/$$name; \
		echo "== $$name for $(FUZZ_SECONDS) s"; \
		./$$fuzzer -max_total_time=$(FUZZ_SECONDS) -max_len=4096 -print_final_stats=1 \
			-artifact_prefix=$(FUZZ_BUILD)/ $(FUZZ_BUILD)/found/$$name fuzz/corpus/$$name \
			|| exit 1; \
	done

$(FUZZ_BUILD)/%_fuzz: fuzz/%_fuzz.c $(SOURCES) $(wildcard include/rc3ds/*.h) $(FUZZ_VENDORED)
	@mkdir -p $(FUZZ_BUILD)
	$(FUZZ_CC) $(FUZZ_CFLAGS) $< $(SOURCES) $(FUZZ_VENDORED) -o $@

$(FUZZ_VENDORED): $(MONOCYPHER)/monocypher.c $(MONOCYPHER)/monocypher.h
	@mkdir -p $(FUZZ_BUILD)
	$(FUZZ_CC) -std=c17 -g -O1 -fsanitize=address,undefined -fno-sanitize-recover=all -c $< -o $@

clean:
	rm -rf build
