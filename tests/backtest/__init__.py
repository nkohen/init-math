"""Lightweight checkpoint-forking discovery backtest harness .

Modules:
  scrubber: Deterministic anti-unblinding transcript and workspace diff scrubber.
  judge:    Position-swapped cross-family pairwise judge with M1-M5 milestone rubric.
  run:      Paired matched-compute checkpoint-forking runner and dry-run harness.
"""
from __future__ import annotations

__all__ = ["judge", "run", "scrubber"]
