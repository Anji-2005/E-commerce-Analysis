# Airflow runtime image (orchestration only). Build context: repository root.
#   docker build -f docker/airflow/Dockerfile -t ecom-analytics/airflow:3.3.2 .
# Base pinned by tag AND multi-arch index digest (Docker Hub, pushed 2026-09-17).
FROM apache/airflow:3.3.2-python3.12@sha256:9df9c8be4096b9cc626bd7cb1f2b8c712eef66c59c615f8c7e6200871ca10bd1

# Providers installed under Airflow's official constraints (vendored copy, so the
# build is reproducible and does not fetch constraints at build time).
COPY --chown=airflow:root requirements/airflow.in requirements/constraints-airflow-3.3.2-py3.12.txt /tmp/req/
RUN pip install --no-cache-dir -r /tmp/req/airflow.in \
      --constraint /tmp/req/constraints-airflow-3.3.2-py3.12.txt

# dbt in its own virtualenv: Airflow calls /opt/dbt-venv/bin/dbt; dbt's dependency
# tree never enters Airflow's interpreter.
USER root
RUN mkdir -p /opt/dbt-venv && chown airflow:root /opt/dbt-venv
USER airflow
COPY --chown=airflow:root requirements/dbt-runtime.lock.txt /tmp/req/
RUN python -m venv /opt/dbt-venv \
 && /opt/dbt-venv/bin/pip install --no-cache-dir -r /tmp/req/dbt-runtime.lock.txt \
 && /opt/dbt-venv/bin/dbt --version

# How Spark is triggered from Airflow (separate venv + JRE here, or a dedicated
# container) is decided with measurements in Phase 7; nothing Spark-related yet.
