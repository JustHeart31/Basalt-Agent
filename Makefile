VENV_BIN := .venv/bin
PYTHON := $(if $(wildcard $(VENV_BIN)/python),$(VENV_BIN)/python,python3)
PYTEST := $(if $(wildcard $(VENV_BIN)/pytest),$(VENV_BIN)/pytest,pytest)
RUFF := $(if $(wildcard $(VENV_BIN)/ruff),$(VENV_BIN)/ruff,ruff)
MYPY := $(if $(wildcard $(VENV_BIN)/mypy),$(VENV_BIN)/mypy,mypy)

.PHONY: help venv install lint format format-check typecheck test test-all check

help:
	@echo "Targets:"
	@echo "  make venv          Create .venv virtual environment"
	@echo "  make install       Install package in editable mode with [dev] dependencies"
	@echo "  make lint          Run ruff linter"
	@echo "  make format        Auto-format code with ruff"
	@echo "  make format-check  Check code formatting without modifying files"
	@echo "  make typecheck     Run mypy strict type checks"
	@echo "  make test          Run offline unit tests (excludes integration)"
	@echo "  make test-all      Run all tests including integration"
	@echo "  make check         Run full quality gate (lint + format-check + typecheck + test)"

venv:
	python3 -m venv .venv

install:
	$(PYTHON) -m pip install -e ".[dev]"

lint:
	$(RUFF) check .

format:
	$(RUFF) format .

format-check:
	$(RUFF) format --check .

typecheck:
	$(MYPY) src tests

test:
	$(PYTEST) -v -m "not integration"

test-all:
	$(PYTEST) -v

check: lint format-check typecheck test
