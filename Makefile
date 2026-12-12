# Chronoscope: top-level convenience targets.
#   make test       build the agent for this machine and run every test
#   make demo       start the web app with the simulated showcase (http://127.0.0.1:8750)
#   make qnx        cross-compile the agent and rt-workload for QNX 8.0 (needs qnxsdp-env.sh sourced)
#   make samples    regenerate the bundled simulated recordings
#   make dist       source zip in dist/

PYTHON ?= python3
ARCH   ?= x86_64
export PYTHONPATH := $(CURDIR)/host

.PHONY: all test test-agent test-host demo qnx linux samples dist clean

all: test

test: test-agent test-host

test-agent:
	$(MAKE) -C agent test

test-host:
	cd host && $(PYTHON) -m unittest discover -s tests -t .
	$(PYTHON) -m chronoscope check samples/healthy.ndjson --budget-us 250

linux:
	$(MAKE) -C agent linux
	$(MAKE) -C examples/rt-workload linux

qnx:
	$(MAKE) -C agent qnx ARCH=$(ARCH)
	$(MAKE) -C examples/rt-workload qnx ARCH=$(ARCH)

demo:
	$(PYTHON) -m chronoscope serve --demo showcase --open

samples:
	$(PYTHON) -m chronoscope simulate showcase  -d 60 -o samples/showcase.ndjson
	$(PYTHON) -m chronoscope simulate healthy   -d 60 -o samples/healthy.ndjson
	$(PYTHON) -m chronoscope simulate inversion -d 60 -o samples/inversion.ndjson

dist:
	mkdir -p dist
	git archive --format=zip --prefix=chronoscope/ -o dist/chronoscope-src.zip HEAD

clean:
	$(MAKE) -C agent clean
	$(MAKE) -C examples/rt-workload clean
	rm -rf dist host/build host/*.egg-info
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
