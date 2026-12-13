-- 039: FIX-11 (docs/fix/FIX-11.md). Runs as pragmati_owner.
--
-- A pod note on a candidate is visible only to who can see that candidate. 005 left pod_notes with tenant and pod only,
-- so the HR exec's note on an exec_band_L9 candidate showed to a recruiter of the same pod. Same predicate as
-- candidate_sources (tenant_and_candidate_visible). A note with no candidate (the seeded demo notes) stays visible to its pod.
-- Only this one policy changes: the eraser has its own policy on pod_notes (018).
alter policy tenant_and_pod on pod_notes
    using (
        tenant_id = nullif(current_setting('app.tenant_id', true), '')
        and pod_id = nullif(current_setting('app.pod_id', true), '')
        and (candidate_id is null or exists (select 1 from candidates c where c.id = candidate_id))
    );
