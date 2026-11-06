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

.PHONY: help setup setup-core setup-spark lock doctor test lint baseline baseline-check cloud-plan \
        cloud-render cloud-external-id snowflake-keygen cloud-lint aws-apply smoke-cloud aws-teardown images \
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

# ---------------------------------------------------------------- Phase 2: cloud foundation
# Offline helpers (no cloud calls):
PLATFORM   := PYTHONPATH=src $(CORE_PY) -m ecom_platform.cli
PUBLIC_KEY ?= $(HOME)/.ecom-analytics/snowflake/rsa_key.pub

cloud-plan: ## Print the concrete resource plan and its approval fingerprint (offline)
	$(PLATFORM) plan

cloud-render: ## Render Snowflake setup SQL into build/snowflake/ for review (offline)
	$(PLATFORM) render $(if $(wildcard $(PUBLIC_KEY)),--public-key $(PUBLIC_KEY),)

cloud-external-id: ## Generate a random external id for the storage integration (offline)
	$(PLATFORM) new-external-id

snowflake-keygen: ## Create an encrypted RSA key pair outside the repo (offline)
	$(PLATFORM) keygen

cloud-lint: ## Validate the CloudFormation template offline (cfn-lint)
	$(CORE_VENV)/bin/cfn-lint infra/aws/ecom-foundation.yaml

# Cloud-changing: each refuses to run unless ECOM_PROVISIONING_APPROVAL equals the
# fingerprint from `make cloud-plan`. Never run without the owner's authorisation.
aws-apply: ## Deploy/update the AWS stack (pass 1, then pass 2 after Snowflake bootstrap)
	$(PLATFORM) aws-apply

smoke-cloud: ## Real S3 -> Snowflake smoke test with a generated fixture; cleans up after itself
	$(PLATFORM) smoke

aws-teardown: ## Delete the AWS stack, all object versions and the bucket (CONFIRM_BUCKET=<name>)
	$(PLATFORM) aws-teardown --confirm-bucket "$(CONFIRM_BUCKET)"

images: ## Build the Airflow and Spark images (needs the Docker daemon)
	docker build -f docker/airflow/Dockerfile -t ecom-analytics/airflow:3.3.2 .
	docker build -f docker/spark/Dockerfile -t ecom-analytics/spark:4.2.0 .

$(PENDING_TARGETS):
	@echo "make $@: PENDING - not implemented in this phase (see docs/IMPLEMENTATION_STATUS.md)." >&2
	@exit 2
