# What We Built

High-level view of the shared recruiting platform, client configurations, built-in safety layer, and outside integrations.

- **Solid border** = real, running application capability.
- **Dashed border** = simulated local service for safe, repeatable demos (the AI screening adapter is real and connects to OpenRouter when live mode is enabled, or to the local simulator in demo mode).

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'fontFamily': 'Inter, -apple-system, BlinkMacSystemFont, sans-serif', 'fontSize': '13px', 'primaryTextColor': '#0F172A', 'lineColor': '#475569', 'edgeLabelBackground': '#FFFFFF'}, 'flowchart': {'nodeSpacing': 20, 'rankSpacing': 36, 'curve': 'basis', 'padding': 10}}}%%
flowchart LR
  classDef person fill:#F1F5F9,stroke:#334155,stroke-width:1.6px,color:#0F172A
  classDef core fill:#FFFFFF,stroke:#0F766E,stroke-width:1.8px,color:#0F172A
  classDef configCB fill:#F0FDFA,stroke:#0F766E,stroke-width:1.6px,color:#134E4A
  classDef configSI fill:#EFF6FF,stroke:#2563EB,stroke-width:1.6px,color:#1E3A8A
  classDef sim fill:#FFFBEB,stroke:#D97706,stroke-width:1.8px,stroke-dasharray:6 4,color:#78350F
  classDef hybrid fill:#F5F3FF,stroke:#7C3AED,stroke-width:1.8px,stroke-dasharray:6 4,color:#4C1D95

  subgraph People["People"]
    direction TB
    P_CB["<b>Carbon Bank HR</b><br/>Recruiters, HR exec &amp; approvers"]:::person
    P_SI["<b>Silico Delivery Lead</b><br/>&amp; team recruiters"]:::person
    P_GM["<b>Hiring Manager</b><br/>Via expiring guest link"]:::person
    P_FDE["<b>FDE</b><br/>Demo operator &amp; inspector"]:::person
  end

  subgraph SafetyBand["Safety Layer Band (Real): Per-client data isolation · Masking before AI · Kill-switch · Spend cap · Audit events"]
    direction LR

    subgraph Core["Shared Core Capabilities (Real)"]
      direction LR
      subgraph Intake["Intake &amp; AI Assist"]
        direction TB
        C_IMP["<b>Import</b><br/>Board files &amp; review queue"]:::core
        C_MSK["<b>Privacy Masking</b><br/>Strips contacts &amp; holds leaks"]:::core
        C_AI["<b>AI Screening</b><br/>Bands &amp; quoted evidence"]:::core
        C_IMP ~~~ C_MSK ~~~ C_AI
      end
      subgraph Decisions["Decisions &amp; Lifecycle"]
        direction TB
        C_SH["<b>Shortlists &amp; Approvals</b><br/>Guest links, interviews &amp; sign-off"]:::core
        C_OH["<b>Offers &amp; Hires</b><br/>Versioned offers &amp; hand-off"]:::core
        C_ER["<b>Erasure &amp; Retention</b><br/>On request or retention timer"]:::core
        C_SH ~~~ C_OH ~~~ C_ER
      end
      Intake --> Decisions
    end

    subgraph Configs["Client Configs (Real)"]
      direction TB
      CFG_CB["<b>Carbon Bank Config</b><br/>Branch + HQ/Risk approvals<br/>Blind CVs hide salary<br/>48h payroll lock"]:::configCB
      CFG_SI["<b>Silico Config</b><br/>White-label theme · Team pods<br/>Blind CVs hide past employers<br/>No recruiter cost display"]:::configSI
    end
  end

  subgraph Outside["Outside Systems"]
    direction TB
    EXT_AI["<b>AI Model via OpenRouter</b><br/>Real adapter · Simulated in demo"]:::hybrid
    EXT_PC["<b>PeopleCore Payroll</b><br/>Simulated (directory &amp; 48h lock)"]:::sim
    EXT_ERP["<b>Bench ERP</b><br/>Simulated (roll-offs, seats &amp; hires)"]:::sim
    EXT_JB["<b>Job Boards</b><br/>Simulated (both clients)"]:::sim
  end

  P_CB --> Core
  P_SI --> Core
  P_GM -->|"Masked CVs only"| C_SH
  P_FDE -.->|"Spend, faults &amp; audit"| SafetyBand

  Configs -.->|"Rules &amp; theme"| Core

  C_AI -->|"Masked text only"| EXT_AI
  C_OH -->|"Held on lock, retried"| EXT_PC
  C_OH <-->|"Signed roll-offs, seats &amp; hires"| EXT_ERP
  C_SH -->|"Open roles posted, closed roles removed"| EXT_JB

  style People fill:#F8FAFC,stroke:#CBD5E1,stroke-width:1.2px
  style SafetyBand fill:#FEF2F2,stroke:#B91C1C,stroke-width:2px,color:#7F1D1D
  style Core fill:#F0FDFA,stroke:#0F766E,stroke-width:1.4px,color:#0F172A
  style Intake fill:#FFFFFF,stroke:#99F6E4,stroke-width:1px,color:#0F172A
  style Decisions fill:#FFFFFF,stroke:#99F6E4,stroke-width:1px,color:#0F172A
  style Configs fill:#FFFFFF,stroke:#CBD5E1,stroke-width:1.2px,color:#0F172A
  style Outside fill:#FFFBEB,stroke:#F59E0B,stroke-width:1.2px,color:#0F172A
```

## Real vs. Simulated

- **Real (built and running):** the web application, background worker, database-enforced client and team isolation, deterministic privacy masking (Carbon Bank blind CVs hide salary; Silico blind CVs hide past employers; both strip contacts and national IDs) and post-mask leak check, per-client AI kill-switch, platform spend cap, append-only audit events, guest review links, Carbon Bank job-requisition dual approvals (Branch + HQ/Risk), offer sign-off (Carbon Bank Branch manager in-band, plus HQ/Risk out-of-band; Silico requires no offer sign-off), interview scheduling with blind scorecards, versioned offers, hire hand-off with retries, erasure and retention (refused for hired candidates and for Silico engineers managed in Bench ERP), public careers listing page, white-label theme and terminology config, and the live OpenRouter AI adapter.
- **Simulated (local services for demos and testing):** PeopleCore payroll (employee directory check and 48-hour monthly payroll lock), Silico Bench ERP (engineer roll-off availability updates, open client seats, and placement webhook), external job-board posting endpoints (shared by both clients), and the demo OpenRouter model (free, repeatable, and supports fault injection on cue).

## Left Out Because Not Built

- **Real SSO / enterprise login:** internal users switch roles through a demo persona picker (guest review links use real signed, expiring tokens).
- **Binary PDF or Word CV parsing:** imports accept structured text exports from recruiting boards rather than parsing `.pdf` or `.docx` attachments directly.
- **Live external payroll, ERP, or job-board credentials:** outside integrations talk to the local simulators (the public careers listing page is real).
- **Candidate self-apply portal:** candidates enter through board imports (existing Silico bench engineers are marked available via Bench ERP roll-off events); there is no public application submission form.
- **Vietnamese interface toggle:** the interface is English only (Vietnamese candidate names and bilingual CVs are supported in data).
- **Full executive pipeline dashboard charts:** deferred; the impact view shows live operational counters rather than chart dashboards.
- **Outbound email and calendar delivery:** guest review links and interview slots are generated and managed in-app rather than emailed out.
