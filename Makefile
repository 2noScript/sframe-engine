.PHONY: prepare build

PYTHON ?= python3
PROFILE ?= dev
JOBS ?= 4

prepare:
	$(PYTHON) scripts/build.py prepare

build:
	$(PYTHON) scripts/build.py build --profile $(PROFILE) --jobs $(JOBS)
