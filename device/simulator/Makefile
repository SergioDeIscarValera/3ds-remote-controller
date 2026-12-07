CC       ?= cc
BUILD    := build
CORE     := ../core
AGENT    := ../agent
NET      := ../net
WARNINGS := -Wall -Wextra -Wpedantic -Wconversion -Wshadow -Wstrict-prototypes -Werror
SANITIZE := -fsanitize=address,undefined -fno-sanitize-recover=all
CFLAGS   := -std=c17 -g -O1 $(WARNINGS) $(SANITIZE) -I$(CORE)/include -I$(AGENT)/include -I$(AGENT)/stdio -I$(NET)/include

SOURCES  := $(wildcard src/*.c) $(wildcard $(CORE)/src/*.c) $(wildcard $(AGENT)/src/*.c) $(wildcard $(AGENT)/stdio/*.c) $(wildcard $(NET)/src/*.c)
HEADERS  := $(wildcard src/*.h) $(wildcard $(CORE)/include/rc3ds/*.h) $(wildcard $(AGENT)/include/rc3ds/*.h) $(wildcard $(AGENT)/stdio/*.h) $(wildcard $(NET)/include/rc3ds/*.h)
TARGET   := $(BUILD)/rc3ds-simulator

.PHONY: all clean

all: $(TARGET)

$(TARGET): $(SOURCES) $(HEADERS)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(SOURCES) -o $@

clean:
	rm -rf $(BUILD)
