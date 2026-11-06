# E-commerce analytics platform - task runner.
# Compatible with GNU Make >= 3.81 (macOS default). On Windows use WSL2 or Git Bash.
# Command status (implemented vs pending) is tracked in docs/IMPLEMENTATION_STATUS.md.

SHELL := /bin/bash
.DEFAULT_GOAL := help

UV            ?= uv
PY_VERSION    := 3.12
# Version-age policy: resolve only distributions published on/before this date
# (>= 14 days before the pin date). Bump deliberately, then run `make lock`.
EXCLUDE_NEWER ?= 2026-10-24
MODE          ?= local

CORE_VENV  := .venv
SPARK_VENV := .venv-spark
CORE_PY    := $(CORE_VENV)/bin/python
SPARK_PY   := $(SPARK_VENV)/bin/python
# doctor is stdlib-only: use the core venv when present, else any python3.
DOCTOR_PY  := $(shell [ -x $(CORE_PY) ] && echo $(CORE_PY) || echo python3)

COMPILE := $(UV) pip compile --universal --python-version $(PY_VERSION) \
           --exclude-newer $(EXCLUDE_NEWER) --quiet

PENDING_TARGETS := replay ingest transform validate publish \
                   events-generate events-process benchmark demo

.PHONY: help setup setup-core setup-spark lock doctor test lint baseline baseline-check \
        notebook check $(PENDING_TARGETS)

help: ## List commands and their status
	@echo "Implemented:"
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | sed 's/^/  /'
	@echo "Pending (exit 2 until implemented): $(PENDING_TARGETS)"

setup: setup-core setup-spark ## Create .venv (core) and .venv-spark from lock files

setup-core:
	$(UV) venv --python $(PY_VERSION) --allow-existing $(CORE_VENV)
	$(UV) pip sync --python $(CORE_PY) requirements/core.lock.txt

setup-spark:
	$(UV) venv --python $(PY_VERSION) --allow-existing $(SPARK_VENV)
	$(UV) pip sync --python $(SPARK_PY) requirements/spark.lock.txt

lock: ## Re-resolve all lock files under the version-age policy
	$(COMPILE) requirements/core.in  -o requirements/core.lock.txt
	$(COMPILE) requirements/spark.in -o requirements/spark.lock.txt
	$(COMPILE) requirements/dbt-runtime.in -o requirements/dbt-runtime.lock.txt

doctor: ## Check prerequisites (MODE=local|integration); never prints secrets
	$(DOCTOR_PY) scripts/doctor.py --mode $(MODE)

test: ## Run local-mode tests incl. fixture + offline SQL parity (excludes integration, notebook)
	$(CORE_PY) -m pytest

lint: ## Ruff lint
	$(CORE_PY) -m ruff check src scripts tests

baseline: ## Regenerate baselines/superstore_baseline.v1.json from the snapshot
	PYTHONPATH=src $(CORE_PY) -m ecom_analytics.baseline

baseline-check: ## Fail if the committed baseline does not reproduce exactly
	PYTHONPATH=src $(CORE_PY) -m ecom_analytics.baseline --check

notebook: ## Execute the analysis notebook start to finish, in place (input must stay unchanged)
	$(CORE_PY) scripts/run_notebook.py

check: lint test baseline-check doctor ## Everything local: lint, tests, baseline reproducibility, doctor
	$(CORE_PY) -m pytest -m notebook

$(PENDING_TARGETS):
	@echo "make $@: PENDING - not implemented in this phase (see docs/IMPLEMENTATION_STATUS.md)." >&2
	@exit 2
