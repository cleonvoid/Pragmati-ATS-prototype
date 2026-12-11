"""Ports: what the core needs from the outside world, as interfaces only.

Five ports, as in the Week 2 architecture diagram (ADR-2026-001):

- HcmDirectoryPort   (built)  is this hire valid in the client's HR system?
- HiringEventsPort   (built)  tell the client's system about a hire or placement
- ApprovalPort       (built)  who approves a requisition (row 10); offers still always approved (row 12)
- ScoringPort        (row 15)  score masked CV text against criteria; client-neutral, chosen by a flag
                     (AI_SCORING_LIVE), not per tenant: app/adapters/scoring/select()
- StoragePort        not built as code: storage is Postgres with RLS for both clients;
                     the difference (RLS by tenant and role vs by pod) is in the policies
                     (db/migrations/002_rls_and_grants.sql), not in Python.

Adapters live in app/adapters/<client>/ and are chosen per tenant by app/config/tenants.py.
Method signatures may be refined by each row's SPEC before its adapter is built.
"""

from app.ports.approval import ApprovalPort
from app.ports.hcm_directory import DirectoryUnavailable, HcmDirectoryPort, HireCheck
from app.ports.hiring_events import Delivery, HiringEventsPort
from app.ports.job_boards import BoardUnavailable, JobBoardPort
from app.ports.scoring import RawScore, ScoringError, ScoringPort, Usage

__all__ = ["ApprovalPort", "BoardUnavailable", "Delivery", "DirectoryUnavailable", "HcmDirectoryPort", "HireCheck",
           "HiringEventsPort", "JobBoardPort", "RawScore", "ScoringError", "ScoringPort", "Usage"]
