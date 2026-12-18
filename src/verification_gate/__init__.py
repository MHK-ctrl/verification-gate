"""verification-gate: an evidence contract for AI agent completion claims."""

from .engine import VerificationEngine
from .evidence import EvidenceStore, default_state_dir, redact_secrets
from .models import ENGINE_VERSION, SCHEMA_VERSION, Status

__version__ = ENGINE_VERSION

__all__ = [
    "EvidenceStore",
    "VerificationEngine",
    "Status",
    "SCHEMA_VERSION",
    "ENGINE_VERSION",
    "__version__",
    "default_state_dir",
    "redact_secrets",
]
