"""Compatibility entry point for the acoustic contract switch batch.

The canonical implementation lives in :mod:`domain.switch`; this module exposes
the same handlers under the feature-oriented names used by the operation catalog.
"""
from domain.switch import (
    drop_reason,
    old_binding_assessment,
    persist_result,
    read_body,
    rerank,
    report,
    report_for,
    rollover,
    switch_contract,
    switch_report,
    switch_version,
)

__all__ = [
    "read_body", "old_binding_assessment", "rerank", "persist_result",
    "drop_reason", "report_for", "switch_version", "switch_contract",
    "report", "switch_report", "rollover",
]
