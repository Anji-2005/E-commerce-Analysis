# Spark event-processing image (separate from Airflow). Build context: repository root.
#   docker build -f docker/spark/Dockerfile -t ecom-analytics/spark:4.2.0 .
# Base pinned by tag AND multi-arch index digest (Docker Hub, pushed 2026-10-21).
FROM python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70

# Java 17 runtime for Spark 4.2 (supports 17/21/25). Debian package versions follow
# the pinned base image's bookworm snapshot; they are not separately pinned.
RUN apt-get update \
 && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
 && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 spark \
 && mkdir -p /opt/spark-venv && chown spark /opt/spark-venv
USER spark
COPY --chown=spark requirements/spark.lock.txt /tmp/req/
RUN python -m venv /opt/spark-venv \
 && /opt/spark-venv/bin/pip install --no-cache-dir -r /tmp/req/spark.lock.txt
ENV PATH=/opt/spark-venv/bin:$PATH \
    PYSPARK_PYTHON=/opt/spark-venv/bin/python
WORKDIR /work
