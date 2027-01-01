PYTHON ?= $(if $(wildcard .venv/bin/python),$(CURDIR)/.venv/bin/python,python3)
RUFF ?= $(if $(wildcard .venv/bin/ruff),.venv/bin/ruff,ruff)
PYTHON_FILES := src tests polya polya.py review.py api_contract.py
export PYTHON

.PHONY: check lint format test test-python test-web typecheck build e2e types examples check-examples

check: lint test typecheck build check-examples

lint:
	"$(RUFF)" check $(PYTHON_FILES)
	"$(RUFF)" format --check $(PYTHON_FILES)
	npm --prefix web run format:check

format:
	"$(RUFF)" check --select I --fix $(PYTHON_FILES)
	"$(RUFF)" format $(PYTHON_FILES)
	npm --prefix web run format

test: test-python test-web

test-python:
	"$(PYTHON)" -B -m unittest discover -s tests -t .

test-web:
	npm --prefix web test

typecheck:
	npm --prefix web run typecheck

build:
	npm --prefix web run build

e2e:
	npm --prefix web run e2e

types:
	"$(PYTHON)" -B api_contract.py

examples:
	node examples/preview.mjs

check-examples:
	node examples/preview.mjs --check
