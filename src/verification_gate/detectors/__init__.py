"""Deterministic detectors that turn hook prose into candidate completion claims."""

from .claims import (
    CLAIM_DETECTOR_VERSION,
    DETECTOR_NAME,
    DetectedClaim,
    detect_claims,
)

__all__ = [
    "CLAIM_DETECTOR_VERSION",
    "DETECTOR_NAME",
    "DetectedClaim",
    "detect_claims",
]
