# Linux/amd64, CPython 3.11.18 (Docker Official Image manifest, not mutable tag).
FROM python:3.11-slim-bookworm@sha256:868a6a1e674d0095a1d8b8c1521a647d7fe811ce10f30a25cad6ab056e921411

# The exact JRE comes from Debian bookworm-security, accepted 2026-11-19.
# Fail if it is no longer available; refresh reviewed pins rather than
# silently using another runtime. Debian's signed repositories verify packages.
RUN apt-get update \
 && apt-get install -y --no-install-recommends 'openjdk-17-jre-headless=17.0.21.1+2-1~deb12u1' \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 metric-evidence \
 && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin metric-evidence \
 && mkdir -p /app/data/processed/session_features /input

WORKDIR /app
COPY requirements.investigation-spark.txt ./
RUN python -c "from importlib.metadata import version; assert version('setuptools') == '79.0.1'; assert version('wheel') == '0.46.3'" \
 && python -m pip install --no-cache-dir --no-build-isolation --require-hashes -r requirements.investigation-spark.txt \
 && python -m pip check

COPY src/clickstream/__init__.py src/clickstream/
COPY src/clickstream/investigation/__init__.py \
     src/clickstream/investigation/fixtures_v2.py \
     src/clickstream/investigation/local_runtime.py \
     src/clickstream/investigation/metrics.py \
     src/clickstream/investigation/packs.py \
     src/clickstream/investigation/registry.py \
     src/clickstream/investigation/spark_input.py src/clickstream/investigation/
COPY scripts/investigation_pack.py scripts/
COPY examples/registry.frozen.json examples/

ENV HOME=/tmp LANG=C.UTF-8 TZ=UTC \
    PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 \
    SPARK_LOCAL_IP=127.0.0.1 \
    PYSPARK_PYTHON=/usr/local/bin/python \
    PYSPARK_DRIVER_PYTHON=/usr/local/bin/python
USER 10001:10001
ENTRYPOINT ["python", "/app/scripts/investigation_pack.py"]
CMD ["--help"]
