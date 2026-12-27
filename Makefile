BLOOD_VERSION := 0.0.25
BLOOD_SHA256  := d480f13c805a11a829297fd5dcc9cb0cef71fbcbbacae87725dd3edaabdbe566
BLOOD_URL     := https://github.com/anomalyco/blood/releases/download/v$(BLOOD_VERSION)/blood-$(BLOOD_VERSION)-macos-arm64.tar.gz
PY            := .venv/bin/python

.PHONY: help venv toolchain test test-fast lint demo clean

help:
	@echo "make venv       create .venv and install crossmatch with dev tools"
	@echo "make toolchain  download Blood $(BLOOD_VERSION) into .toolchain (checksum verified)"
	@echo "make test       all tests, including the ones that need Blood"
	@echo "make test-fast  tests that do not need Blood"
	@echo "make lint       ruff"
	@echo "make demo       scan, prime, draft, corpus and transplant the example"

venv:
	python3 -m venv .venv
	$(PY) -m pip install -q -e '.[dev]'

toolchain: .toolchain/blood

.toolchain/blood:
	mkdir -p .toolchain
	curl -fsSL -o .toolchain/blood.tgz $(BLOOD_URL)
	echo "$(BLOOD_SHA256)  .toolchain/blood.tgz" | shasum -a 256 -c -
	tar -xzf .toolchain/blood.tgz -C .toolchain
	rm .toolchain/blood.tgz
	.toolchain/blood --version

test:
	$(PY) -m pytest -q

test-fast:
	$(PY) -m pytest -q -m "not blood"

lint:
	$(PY) -m ruff check src tests examples

demo: .toolchain/blood
	rm -rf out/demo && mkdir -p out/demo
	cp tests/fixtures/c/arith.c out/demo/
	.venv/bin/crossmatch scan out/demo/arith.c
	.venv/bin/crossmatch prime out/demo/arith.c out/demo/port
	.venv/bin/crossmatch draft out/demo/arith.c out/demo/port --domain fib.n=0:25
	.venv/bin/crossmatch loop out/demo/arith.c out/demo/port --only gcd \
	    --command "$(PY) examples/scripted_drafter.py" --corpus out/demo/corpus
	.venv/bin/crossmatch corpus out/demo/arith.c out/demo/port out/demo/corpus
	.venv/bin/crossmatch transplant out/demo/arith.c out/demo/port out/demo/transplant

clean:
	rm -rf out build dist .pytest_cache .ruff_cache src/*.egg-info
