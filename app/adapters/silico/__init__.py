"""Silico's adapters: no HR system (NoHcmDirectory) and the Bench ERP (BenchErpEvents). tenants.py names them by this package path."""

from app.adapters.silico.approval import ClientErpApproval
from app.adapters.silico.bench_erp import BenchErpEvents, NoHcmDirectory

__all__ = ["BenchErpEvents", "ClientErpApproval", "NoHcmDirectory"]
