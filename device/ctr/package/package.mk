#---------------------------------------------------------------------------------
# package.mk - adds `cia` and `cci` (.3ds) targets on top of the devkitPro
# application template. Include it at the END of a game's Makefile, outside the
# BUILD branch, after setting:
#
#   APP_TITLE, APP_DESCRIPTION, APP_AUTHOR
#   APP_PRODUCT_CODE   e.g. CTR-H-HELO   (any text, FreeProductCode is on)
#   APP_UNIQUE_ID      e.g. 0xF0001      (0x300-0xF7FFF; must be unique per game)
#   BANNER_IMAGE       png 256x128       (default: banner.png)
#   BANNER_AUDIO       wav, <=3s         (default: banner.wav)
#   ICON               png 48x48         (default: icon.png)
#---------------------------------------------------------------------------------
COMMON_DIR     := $(dir $(lastword $(MAKEFILE_LIST)))
RSF            ?= $(COMMON_DIR)app.rsf
BANNER_IMAGE   ?= banner.png
BANNER_AUDIO   ?= banner.wav
ICON           ?= icon.png
APP_ROMFS_DIR  ?= $(if $(ROMFS),$(ROMFS),$(COMMON_DIR)empty_romfs)

PKG_DIR        := $(BUILD)/pkg
BANNER_BIN     := $(PKG_DIR)/banner.bnr
ICON_BIN       := $(PKG_DIR)/icon.icn

MAKEROM_FLAGS  := -rsf $(RSF) -elf $(TARGET).elf \
                  -icon $(ICON_BIN) -banner $(BANNER_BIN) -exefslogo \
                  -DAPP_TITLE="$(APP_TITLE)" \
                  -DAPP_PRODUCT_CODE="$(APP_PRODUCT_CODE)" \
                  -DAPP_UNIQUE_ID="$(APP_UNIQUE_ID)" \
                  -DAPP_ROMFS="$(APP_ROMFS_DIR)" \
                  -DAPP_SYSTEM_MODE="64MB" -DAPP_SYSTEM_MODE_EXT="Legacy"

.PHONY: cia cci packages

packages: cia cci

$(PKG_DIR):
	@mkdir -p $@

$(BANNER_BIN): $(BANNER_IMAGE) $(BANNER_AUDIO) | $(PKG_DIR)
	@bannertool makebanner -i $(BANNER_IMAGE) -a $(BANNER_AUDIO) -o $@ >/dev/null
	@echo built ... $(notdir $@)

$(ICON_BIN): $(ICON) | $(PKG_DIR)
	@bannertool makesmdh -s "$(APP_TITLE)" -l "$(APP_DESCRIPTION)" -p "$(APP_AUTHOR)" -i $(ICON) -o $@ >/dev/null
	@echo built ... $(notdir $@)

cia: all $(BANNER_BIN) $(ICON_BIN)
	@makerom -f cia -o $(TARGET).cia -target t $(MAKEROM_FLAGS)
	@echo built ... $(TARGET).cia

cci: all $(BANNER_BIN) $(ICON_BIN)
	@makerom -f cci -o $(TARGET).3ds -target d $(MAKEROM_FLAGS)
	@echo built ... $(TARGET).3ds
