"""Fresh loopback Spark process guard for operator CLI entrypoints.

The supported path is the pinned pip PySpark distribution in a dedicated,
operator-controlled process, not an already initialized notebook or gateway.
This guard refuses known remote/launcher configuration before importing Spark;
it is not a sandbox against malicious code installed by the same OS user.
"""
from __future__ import annotations

import os
import sys
from typing import Any

UNSAFE_SPARK_ENV = (
    "SPARK_REMOTE", "SPARK_CONNECT_MODE_ENABLED", "SPARK_API_MODE",
    "PYSPARK_SUBMIT_ARGS", "SPARK_CONF_DIR", "SPARK_HOME", "SPARK_MASTER", "MASTER",
    "PYSPARK_GATEWAY_PORT", "PYSPARK_GATEWAY_SECRET", "SPARK_SUBMIT_OPTS",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS",
    "PYSPARK_DRIVER_PYTHON_OPTS", "SPARK_LOCAL_HOSTNAME",
    "HADOOP_CONF_DIR", "YARN_CONF_DIR", "SPARK_DIST_CLASSPATH", "SPARK_CLASSPATH",
    "SPARK_LAUNCHER_OPTS", "SPARK_DRIVER_OPTS", "SPARK_JAVA_OPTS",
    "SPARK_ENV_LOADED", "CLASSPATH",
)


class LocalRuntimeError(ValueError):
    """Fixed safe code; no inherited variable value or Spark exception."""


def require_fresh_local_runtime() -> None:
    if (
        any(name in os.environ for name in UNSAFE_SPARK_ENV)
        or os.environ.get("SPARK_LOCAL_IP", "127.0.0.1") != "127.0.0.1"
    ):
        raise LocalRuntimeError("unsafe_spark_environment")

    # No Spark imports, RPC or gateway startup here. In pinned PySpark 3.5,
    # these private class attributes track pre-existing state. Refuse rather
    # than getOrCreate/reuse/stop a Spark process that the CLI does not own.
    context = getattr(sys.modules.get("pyspark.context"), "SparkContext", None)
    if (
        getattr(context, "_active_spark_context", None) is not None
        or getattr(context, "_gateway", None) is not None
    ):
        raise LocalRuntimeError("existing_spark_runtime")
    session = getattr(sys.modules.get("pyspark.sql.session"), "SparkSession", None)
    if (
        getattr(session, "_instantiatedSession", None) is not None
        or getattr(session, "_activeSession", None) is not None
        or "pyspark.sql.connect.session" in sys.modules
    ):
        raise LocalRuntimeError("existing_spark_runtime")


def require_owned_local_session(spark: Any) -> None:
    """Defence in depth after creation and before accessing any input."""
    config = spark.sparkContext.getConf()
    if (
        spark.sparkContext.master != "local[2]"
        or config.get("spark.driver.host", "") != "127.0.0.1"
        or config.get("spark.driver.bindAddress", "") != "127.0.0.1"
        or config.get("spark.hadoop.fs.defaultFS", "") != "file:///"
        or config.get("spark.sql.session.timeZone", "") != "UTC"
    ):
        raise LocalRuntimeError("local_spark_required")
