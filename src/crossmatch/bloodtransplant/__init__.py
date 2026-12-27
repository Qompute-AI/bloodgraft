"""BloodTransplant: prove a port against a sanitized C oracle, then route callers to it."""

from .candidate import Candidate, CandidateError, CandidateResult, DylibCandidate
from .check import (
    DIFFERS,
    ERROR,
    MATCHED,
    UNPROVEN,
    CheckConfig,
    Counterexample,
    Verdict,
    check_function,
    check_many,
)
from .inputs import edge_values, generate_inputs
from .oracle import Oracle, OracleError, OracleResult

__all__ = [
    "DIFFERS", "ERROR", "MATCHED", "UNPROVEN",
    "Candidate", "CandidateError", "CandidateResult", "CheckConfig", "Counterexample",
    "DylibCandidate", "Oracle", "OracleError", "OracleResult", "Verdict",
    "check_function", "check_many", "edge_values", "generate_inputs",
]
