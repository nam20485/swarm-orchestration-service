# Plans directory layout

Two states, two places:

- **Top level — still open.** A doc here is awaiting implementation or an owner
  decision. Each carries its own status header:
  - [`old-stack-decommission.md`](old-stack-decommission.md) — PLAN ONLY;
    executes on owner direction once the new listener has the Caddy route and
    has soaked.
  - [`charlie68-incident-followups.md`](charlie68-incident-followups.md) —
    DECIDED 2026-10-24, ready for implementation (D1 a+b driver liveness +
    chunking; D2 = migration S1 with `zai-coding-plan/glm-5.3`; D3 template
    case-guard; D4 canary; D6 autonomous PR cycle — 3-round budget, green +
    zero-threads merge). Out of the 2026-10-23 charlie68 incident.
  - [`rev2-state-map-design.md`](rev2-state-map-design.md) — APPROVED
    (direction C, 2026-10-24; implementation started 2026-11-10): the
    C-design orchestration prompt — one compact rev2 state map + canonical
    contracts replacing the vague Phase-3 directions (mechanical knowledge,
    dynamic execution), absorbing D6's autonomous PR cycle, adding durable
    memory/rules division of labor, and sequencing Stages 0–5 across the
    charlie68 follow-ups. Supersedes PR #53's mechanical design (kept for
    posterity); the vendored reference prompt lives at
    `docs/reference/orchestration_prompt.jinja2.md`.
  - [`opencode-auto-background-research.md`](opencode-auto-background-research.md) —
    COMPLETE (2026-11-20, researcher report): opencode 2.3.2 auto-converts foreground
    shell commands to background jobs at a hardcoded 2-minute timeout AND instructs the
    model to end its turn — no config kill-switch exists; the per-call `timeout`
    parameter is the only lever. Also pins the mcp-agent-mail config source (a
    home-level `~/opencode.json` inherited by every project; fixed). Evidence base for
    map Decisions 13/14 and the turn-bounded row's final wording.
  - [`grandparent-upstream-graft.md`](grandparent-upstream-graft.md) — PARKED,
    trigger-gated (only when something is needed from the grandparent repo).
  - [`turing-alpha-bot-account.md`](turing-alpha-bot-account.md) — PROPOSED;
    Phase A/B both need an explicit owner go/no-go.
  - [`webui-plan.md`](webui-plan.md) — COMPLETE (W0–W2 merged as #35–#37 on
    2026-10-15/16); W3 exposure is owner-parked — the page stays
    listener-local (loopback/SSH tunnel only).
  - [`opencode-v2-config-migration.md`](opencode-v2-config-migration.md) — PLAN
    (owner-approved direction 2026-10-16); migrate the stamped clone config
    surface to opencode v2: root `opencode.json`, credential strategy, the
    existing clone fleet. PR #38 already fixed the receiver's spawn side.
  - [`harness-trace-parity.md`](harness-trace-parity.md) — IN PROGRESS;
    S1 (stderr trace capture), S2, and S5 (idle watchdog) landed; the S3
    noise filter, S4 golden `harness.log` rendering, and S6 docs are
    unstarted.
  - [`qwen-code-features-for-the-swarm.md`](qwen-code-features-for-the-swarm.md)
    — NEEDS PLANS; a harvested shortlist of Qwen Code features to evaluate
    for the swarm (e.g. the evidence-based verification policy), each item
    awaiting its own plan.
  - [`qwen-migration-evidence-ledger.md`](qwen-migration-evidence-ledger.md) —
    LIVING RECORD (2026-12-24); per load-bearing decision of the Qwen migration,
    what it rests on and how strongly — **measured / read / inferred /
    unverified**, with the command, run id or dated source named. Also records
    the six claims that reversed during the session and their common mechanism,
    and what would invalidate the landed work. Written after the owner's
    correction that repeated reversals made the architecture unassessable.
  - [`model-attribution-in-run-trace.md`](model-attribution-in-run-trace.md) —
    PROPOSED, captured for follow-up (2026-12-24, not started); a dispatch run
    never records which model served it, so a run's model is only inferable from
    pins. Records the predecessor's banner-derived `Model:` line, the evidence
    that the current stream is unfiltered but `model.updated` arrives with
    `event.data={}`, and that raising the log level was probed and does not help.
    Two options: read the client's HTTP API (observed) or record the resolved pin
    (labelled inference).
  - [`qwen-migration-strategy.md`](qwen-migration-strategy.md) — DECIDED
    (2026-12-24); the z.ai → Qwen option catalogue now that the z.ai coding
    plan is gone: min (1a literal / 1b corrected), two intermediates
    (opencode-only consolidation, additive Qwen Code ACP client) and the full
    conversion, plus the cross-cutting items and the probe register P1–P5.
    Records why the dispatch path drives opencode rather than ZCode, and why
    the strip script destroys the king's Qwen pin at mint time. The owner chose
    1b and rejected option A and the anthropic-proxy workaround; 1b is landed
    ([`completed/qwen-min-model-swap.md`](completed/qwen-min-model-swap.md)).
    Options B and 2 stay recorded as sequels, not work in flight.
  - [`skill-plan.md`](skill-plan.md) — REVISED (Option A selected; the owner
    answers are recorded under Design decisions); the natural-language
    orchestration skill awaits implementation.
  - [`skill-plan-review.md`](skill-plan-review.md) — companion cross-check
    review of `skill-plan.md`'s claims against the tree; kept alongside the
    plan it audits.
  - [`dispatch-in-live-checkout.md`](dispatch-in-live-checkout.md) — LANDED
    (PR #23, merged 2026-09-19); retained at the top level as the living spec
    for the dual agent environments while M1/M2 items stay open.
  - [`SWARM_PARALLEL_COMPILATION_PLAN.md`](SWARM_PARALLEL_COMPILATION_PLAN.md) —
    upstream template surface (exists in `upstream/development` and is
    referenced by `.zcode/agents/swarm-orchestrator.md`). It stays at this path
    so upstream merges stay mechanical; its tiers 3–4 remain deferred upstream.
- [`completed/`](completed/) — landed and merged. Nothing here is pending; the
  docs are kept as the design history of the service, including the
  simplification plan that built it and the workflow-launch2 launcher fold
  (PR #20; its §9 follow-ups stay owner-gated), and the Qwen pin migration
  ([`qwen-min-model-swap.md`](completed/qwen-min-model-swap.md), PR #70 — the
  decision log D1–D5, probe evidence P1/P2b/P3, and the measured reasoning and
  cost figures; its Harness-tool boundary finding stays owner-gated).

When a top-level plan finishes (or a parked one is executed), move it into
`completed/` in the same change that lands the work, and repoint inbound
references.
