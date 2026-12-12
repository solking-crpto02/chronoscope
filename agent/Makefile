# chronoscope-agent build
#
#   make qnx                 # QNX OS 8.0, x86_64 (QEMU / x86 boards)  -> build/qnx-x86_64/
#   make qnx ARCH=aarch64le  # QNX OS 8.0, ARMv8 (Raspberry Pi 4 etc.) -> build/qnx-aarch64le/
#   make linux               # development build on a Linux host       -> build/linux/
#   make test                # unit tests (Linux host)
#
# QNX builds need the QNX SDP 8.0 environment loaded first:
#   source ~/qnx800/qnxsdp-env.sh
#
# SPDX-License-Identifier: MIT

ARCH      ?= x86_64
BUILD     ?= build
COMMON    := src/cs_agent.c src/cs_json.c src/cs_probe.c src/cs_transport.c
WARN      := -Wall -Wextra -Wno-unused-parameter
OPT       := -O2

# ---- QNX OS 8.0 (qcc, gcc_nto<arch> variant) -----------------------------
QCC       ?= qcc
QNX_V     := -Vgcc_nto$(ARCH)
QNX_OUT   := $(BUILD)/qnx-$(ARCH)
QNX_CFLAGS:= $(QNX_V) -std=gnu11 $(OPT) $(WARN) -D_QNX_SOURCE
QNX_LIBS  := -lsocket

# ---- Linux development build --------------------------------------------
CC        ?= cc
LNX_OUT   := $(BUILD)/linux
LNX_CFLAGS:= -std=gnu11 $(OPT) $(WARN) -D_GNU_SOURCE -pthread
LNX_LIBS  := -pthread

.PHONY: all qnx linux test clean

all: linux

qnx: $(QNX_OUT)/chronoscope-agent

$(QNX_OUT)/chronoscope-agent: $(COMMON) src/platform_qnx.c src/*.h
	@mkdir -p $(QNX_OUT)
	$(QCC) $(QNX_CFLAGS) -o $@ $(COMMON) src/platform_qnx.c $(QNX_LIBS)
	@echo "built $@ for QNX OS 8.0 ($(ARCH))"

linux: $(LNX_OUT)/chronoscope-agent

$(LNX_OUT)/chronoscope-agent: $(COMMON) src/platform_linux.c src/*.h
	@mkdir -p $(LNX_OUT)
	$(CC) $(LNX_CFLAGS) -o $@ $(COMMON) src/platform_linux.c $(LNX_LIBS)

$(LNX_OUT)/test_agent: tests/test_agent.c src/cs_json.c src/cs_probe.c src/platform_linux.c src/*.h
	@mkdir -p $(LNX_OUT)
	$(CC) $(LNX_CFLAGS) -Isrc -o $@ tests/test_agent.c src/cs_json.c src/cs_probe.c src/platform_linux.c $(LNX_LIBS)

test: $(LNX_OUT)/test_agent $(LNX_OUT)/chronoscope-agent
	$(LNX_OUT)/test_agent
	sh tests/smoke.sh $(LNX_OUT)/chronoscope-agent

clean:
	rm -rf $(BUILD)
