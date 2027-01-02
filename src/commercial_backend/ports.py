"""Inbound/outbound contracts; no infrastructure imports.

A future asynchronous API must invoke synchronous legacy adapters in bounded
workers, not execute PDF/model CPU workloads on an event loop.
"""
from typing import Protocol
from .domain import GateSummary

class GateRepository(Protocol):
    def get_summary(self, run_id: str) -> GateSummary: ...
