# rt-workload - demo workloads for Chronoscope
#   make qnx [ARCH=aarch64le]   QNX OS 8.0 (needs qnxsdp-env.sh sourced)
#   make linux                  development build
# SPDX-License-Identifier: MIT

ARCH  ?= x86_64
BUILD ?= build
WARN  := -Wall -Wextra

.PHONY: all qnx linux clean
all: linux

qnx: $(BUILD)/qnx-$(ARCH)/rt-workload
$(BUILD)/qnx-$(ARCH)/rt-workload: rt_workload.c
	@mkdir -p $(dir $@)
	qcc -Vgcc_nto$(ARCH) -std=gnu11 -O2 $(WARN) -o $@ $<

linux: $(BUILD)/linux/rt-workload
$(BUILD)/linux/rt-workload: rt_workload.c
	@mkdir -p $(dir $@)
	$(CC) -std=gnu11 -O2 $(WARN) -pthread -o $@ $<

clean:
	rm -rf $(BUILD)
