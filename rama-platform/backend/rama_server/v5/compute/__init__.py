"""V5 computation foundations (WP-21) — typed job contract, allowlisted safe
executor, and provenance manifests for tabular data computations.

See ``executor`` module docstring for the explicit sandbox boundary.
"""
from .contracts import (
    SCHEMA_VERSION,
    EXECUTOR_VERSION,
    ComputeEnv,
    ComputeOp,
    ComputeResult,
    ComputationJob,
    InputProvenance,
    InputRef,
    JobStatus,
    ProvenanceManifest,
    TransformationSpec,
    compute_code_hash,
)
from .executor import (
    ComputeError,
    ComputeService,
    SafeTabularExecutor,
    build_job,
    resolve_input_uri,
)
from .io import InputError, Table, load_table
from .ops import OPS

__all__ = [
    "SCHEMA_VERSION", "EXECUTOR_VERSION",
    "ComputeEnv", "ComputeOp", "ComputeResult", "ComputationJob",
    "InputProvenance", "InputRef", "JobStatus", "ProvenanceManifest",
    "TransformationSpec", "compute_code_hash",
    "ComputeError", "ComputeService", "SafeTabularExecutor", "build_job",
    "resolve_input_uri", "InputError", "Table", "load_table", "OPS",
]
