# One Candidate's Journey

End-to-end path of a candidate from intake to hire (and the separate erasure lifecycle), marking every **human decision point** and every place where **AI is never allowed to decide**.

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'fontFamily': 'Inter, -apple-system, BlinkMacSystemFont, sans-serif', 'fontSize': '13px', 'primaryTextColor': '#0F172A', 'lineColor': '#475569', 'edgeLabelBackground': '#FFFFFF'}, 'flowchart': {'nodeSpacing': 22, 'rankSpacing': 34, 'curve': 'basis', 'padding': 10}}}%%
flowchart TB
  classDef auto fill:#F8FAFC,stroke:#475569,stroke-width:1.6px,color:#0F172A
  classDef ai fill:#F5F3FF,stroke:#7C3AED,stroke-width:1.8px,color:#4C1D95
  classDef human fill:#FFFBEB,stroke:#D97706,stroke-width:2px,color:#78350F
  classDef guard fill:#FEF2F2,stroke:#B91C1C,stroke-width:2px,color:#7F1D1D
  classDef erase fill:#F0FDFA,stroke:#0F766E,stroke-width:1.6px,stroke-dasharray:6 4,color:#134E4A

  subgraph Before["Automatic steps — AI only assists"]
    direction LR
    S1["<b>1. Import</b><br/>Board file upload<br/>Deduplicated into pool"]:::auto
    S2["<b>2. Privacy Mask</b><br/>Strips contacts, IDs<br/>&amp; client-specific fields"]:::auto
    HELD["<b>Held Back Safely</b><br/>Hidden contact found<br/>Never sent to AI"]:::guard
    S3["<b>3. AI Screening</b><br/>Bands + quoted evidence<br/><i>AI assists only —<br/>cannot reject or advance</i>"]:::ai
    EXEC["<b>Confidential Executive Guardrail</b><br/>Executive records never sent to AI<br/>and hidden from recruiters"]:::guard
    S1 --> S2
    S2 -->|"Leak found"| HELD
    S2 -->|"Clean mask"| S3
    EXEC -.->|"Enforced"| S3
  end

  subgraph Bottom[" "]
    direction LR
    subgraph HumanZone["Human Decisions Only — AI Is Never Allowed to Decide Here"]
      direction LR
      S4["<b>4. Human Shortlist</b><br/><b>HUMAN DECISION</b><br/>Low match needs reason<br/>Cross-team pitch warning"]:::human
      S5["<b>5. Guest Approval</b><br/><b>HUMAN DECISION</b><br/>Expiring link · Masked CV<br/>Approve or decline"]:::human
      S6["<b>6. Offer &amp; Sign-off</b><br/><b>HUMAN DECISION</b><br/>Versioned counter-offers<br/>Carbon Bank: Branch (+HQ/Risk out of band)<br/>Silico: none"]:::human
      S7["<b>7. Confirmed Hire</b><br/><b>HUMAN DECISION</b><br/>Hand-off to Payroll<br/>or Bench ERP"]:::human
      S4 -->|"Masked list"| S5
      S5 -->|"Approved"| S6
      S6 -->|"Accepted"| S7
    end
    S8["<b>Erasure: on request or retention timer</b><br/>Not triggered by a decline<br/>Refused if hired or managed in Bench ERP<br/>Deletes personal data · Keeps audit trail"]:::erase
    HumanZone ~~~ S8
  end

  Before -->|"Quotes only"| Bottom

  style Before fill:#FFFFFF,stroke:#CBD5E1,stroke-width:1.2px
  style HumanZone fill:#FFFDF5,stroke:#F59E0B,stroke-width:1.6px
  style Bottom fill:#FFFFFF,stroke:#FFFFFF
```

## Human Decision Points & AI Boundaries

- **Step 1 — Import:** external candidates enter through board file uploads and are deduplicated into the shared pool. *(Silico's existing bench engineers are not imported here; a Bench ERP roll-off event marks an existing engineer as available.)*
- **Step 2 — Privacy Mask:** strips personal contacts, national IDs, and client-configured fields (salary for Carbon Bank; past employers for Silico). If a hidden contact remains after masking, the CV is held back for human review and never sent to AI.
- **Step 3 — AI Screening (AI assists only):** scores masked CV text against written criteria, cites verbatim excerpts, and highlights missing signals. AI can never auto-reject, auto-advance, or score confidential executive records.
- **Step 4 — Human Shortlist:** a recruiter chooses who advances. Advancing a low-alignment candidate requires a written justification; pitching an engineer already active with another team requires an explicit acknowledgement (without revealing the other team's client). Recruiters can also record structured disagreement with any AI score.
- **Step 5 — Guest Approval Link:** an external hiring manager or client reviews masked CVs through a signed, expiring, revocable link and records their approve/decline decision (and optional interview slot pick / feedback).
- **Step 6 — Offer & Sign-off:** humans draft offers and counter-offers (every version kept). At Carbon Bank, offers inside the salary band need Branch manager sign-off and out-of-band offers add HQ/Risk sign-off; Silico offers require no sign-off. *(Carbon Bank job requisitions always require both Branch and HQ/Risk approvals before opening.)*
- **Step 7 — Confirmed Hire:** a human confirms the hire; the background worker reliably hands it off to PeopleCore payroll (holding automatically during the 48-hour monthly payroll lock) or Silico's Bench ERP.
- **Erasure (Separate Lifecycle — Request or Retention Timer):** declining a candidate does **not** erase them. Erasure runs only on explicit request or automatically on the retention timer, and removes personal details, CV, notes, and screening quotes while keeping the append-only audit trail. Erasure is refused for hired candidates and for Silico engineers managed in Bench ERP ("Managed by Bench ERP; erase there").

## Left Out Because Not Built

- **Automated candidate messaging or rejection emails:** rejections and follow-ups happen outside the app; there is no automated email workflow.
- **Background check or e-signature vendor integration:** offer acceptance is recorded inside the app rather than through an external e-sign provider.
- **Real binary PDF / Word parsing:** intake uses structured board exports with CV text rather than extracting text from uploaded `.pdf`/`.docx` files.
- **Public candidate self-application flow:** candidates enter through board uploads (or existing Bench ERP records), not a public apply form.
- **Direct live payroll / ERP production connections:** Step 7 hands off to the local PeopleCore and Bench ERP simulators in this prototype.
