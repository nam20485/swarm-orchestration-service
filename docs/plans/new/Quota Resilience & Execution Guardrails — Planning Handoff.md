# **Problem Brief: Quota Resilience & Execution Guardrails**

**Target Repository:** nam20485/swarm-orchestration-service

**Audience:** Planning Agent / Dev Team

**Scope:** Two operational and cost-efficiency risks in headless opencode acp dispatch that directly impact quota sustainability on capped plans (e.g., Z.ai GLM Coding Plan Pro: 12,000 credits / 5h, 60,000 credits / week).

## **Problem 1: Unbounded Loop Risk**

### **Summary**

Headless opencode acp sessions have no default hard execution ceiling or progress-based loop guard. A session stuck in a reasoning loop or repetitive tool-retry cycle can run indefinitely while continually resetting the idle watchdog, exhausting an entire 5-hour or weekly quota pool in a single runaway dispatch.

### **Current Behavior in Repo**

* **ACP\_IDLE\_TIMEOUT (default: 300s)** in src/webhook\_receiver/config.py / acp\_host.py acts purely as a *liveness* watchdog: **any** ACP session/update event (agent\_thought\_chunk, agent\_message\_chunk, agent\_tool\_call, agent\_plan\_update, etc.) resets the timer. As noted in README.md and docs/usage.md, a live session is never killed on elapsed time.  
* **ACP\_PROMPT\_TIMEOUT (default: 0\)** is disabled by default, making total wall-clock bounding strictly opt-in.  
* **acp\_host.py** does not currently enforce turn/tool-call ceilings, token/credit budgets, or repetition/stagnation detection across session/update traffic.

### **Operational Impact**

* Models such as GLM-5.4 can occasionally enter protracted thinking loops (agent\_thought\_chunk storms) or repetitive failing agent\_tool\_call retry cycles.  
* Because each streamed thought chunk or retry emits an ACP session/update, ACP\_IDLE\_TIMEOUT never fires.  
* In unattended autonomous execution, one runaway envelope can burn thousands of credits silently, exhausting the 5-hour or weekly quota and causing subsequent queued PromptInfo envelopes to fail (prompt\_consumed {ok: false}).

### **Constraints & Repo Context**

* **Don't clip legitimate long workflows:** Prior migration notes (docs/plans/opencode-v2-config-migration.md) flagged that a small, one-size-fits-all ACP\_PROMPT\_TIMEOUT can prematurely terminate valid long-running workflows (such as gh-issue-tracking-init or multi-step implementation runs).  
* **Fail-closed semantics:** Guardrail terminations must cleanly tear down the child opencode acp process, release any provisioned workspace/sandbox, and surface a clear prompt\_consumed {ok: false} outcome without poisoning the FIFO queue.  
* **Existing observability hooks:** acp\_host.py already observes all ACP session/update kinds and streams them to event\_store.py (SSE /events and durable JSONL under ACP\_TRACE\_ROOT), making progress tracking feasible without protocol changes.

### **Candidate Directions for Planning**

1. **Tiered / Default-On Wall-Clock Guardrails:** Replace the disabled ACP\_PROMPT\_TIMEOUT=0 default with either a conservative global safety ceiling or per-label-class ceilings (e.g., tighter cap for lightweight tracking/triage labels vs. implementation:ready / planning runs).  
2. **Stagnation & Thrashing Detection in acp\_host.py:** Add progress-aware watchdogs on the ACP update stream—for example:  
   * Max continuous agent\_thought\_chunk duration or byte/chunk count without an intervening tool call or message output.  
   * Consecutive identical or failing agent\_tool\_call loop detection (circuit breaker after ![][image1] repeated failures/signatures).  
   * Configurable max tool-call / turn cap per envelope.  
3. **Structured Guardrail Telemetry:** Emit distinct failure reasons/metadata in EventStore and /runs (e.g., idle\_timeout vs. prompt\_timeout vs. loop\_guard\_triggered) so operators can calibrate thresholds from historical events.jsonl traces.

### **Definition of Done (Acceptance Criteria)**

* A simulated runaway session (continuous agent\_thought\_chunk stream or repeating failing tool call) is terminated deterministically before burning unbounded time/quota, even while emitting session/update events faster than ACP\_IDLE\_TIMEOUT.  
* Legitimate long-running workflows (gh-issue-tracking-init, multi-round implementation) continue to complete without false-positive kills.  
* All unit/simulator tests and validation.ps1 remain green.

## **Problem 2: Cold Sessions Tax Prompt Cache Hit Rate**

### **Summary**

Because every accepted webhook spawns a brand-new cold opencode acp session (session/new) and tears it down upon completion, every work item pays a repeated cold-start context tax. On credit-tiered providers where uncached input carries a steep multiplier, frequent small/medium webhook dispatches disproportionately inflate quota burn.

### **Current Behavior in Repo**

* **One cold session per envelope** (docs/architecture.md, src/webhook\_receiver/acp\_host.py): Every accepted issues.labeled delivery creates a frozen PromptInfo envelope in prompt\_queue.py, builds a prompt via prompt\_builder.py (canonical rev2 state map \+ label/issue context), spawns a fresh opencode acp process in the target workspace (ACP\_CLONE\_ROOT or SANDBOX\_ENABLED), and exits on end\_turn.  
* Each fresh session independently ingests baseline system/harness instructions, AGENTS.md, .agents/skills/ metadata, the prompt\_builder.py state map, and initial gh issue/tracking state lookups.

### **Operational Impact**

* Under Z.ai GLM-5.4 credit weights, **fresh uncached input costs 4.6 credits / 10k tokens vs. 1.1 credits / 10k tokens for cached input (\~4.2× penalty per token)**.  
* When workflows fan out into sequences of smaller label-driven envelopes (or frequent tracking/triage dispatches), repeated uncached cold-start ingestion erodes the effective cache hit rate and cuts weekly runnable envelopes significantly compared to warmer or prefix-aligned execution.

### **Constraints & Repo Context**

* **Preserve crash isolation by default:** The "no always-on agent server" architecture (docs/plans/completed/orchestrator-service-simplification.md) was chosen deliberately to avoid long-lived container/server drift and guarantee clean per-envelope isolation. Plans should not blindly re-introduce a stateful opencode serve monolith without weighing isolation and failure-mode regressions.  
* **Dual workspace modes:** Any solution must account for both mutually exclusive environments—ACP\_CLONE\_ROOT (persistent host checkout) and SANDBOX\_ENABLED (ephemeral SwarmSandbox snapshot via docker cp).  
* **Model neutrality:** Currently the listener never pins a model (docs/architecture.md), letting opencode resolve agent/model at prompt time.

### **Candidate Directions for Planning**

1. **Cross-Session Prompt Prefix Stability (Highest Leverage / Lowest Risk):** Audit prompt\_builder.py and workspace harness files (AGENTS.md, rules, skill definitions) to guarantee that all static boilerplate forms a **byte-identical leading prefix** across dispatches, pushing every dynamic field (issue number, delivery ID, timestamps, label name, live gh output) strictly to the tail. This enables provider-side cross-session prefix caching even across cold opencode acp processes without sacrificing process isolation.  
2. **Cold-Start Context Hygiene:** Measure baseline turn-1 input token size per label class (from ACP\_TRACE\_ROOT / harness logs) and trim or lazily load unnecessary upfront context (e.g., large skill bodies or verbose gh dumps) when not relevant to the dispatched label class.  
3. **Dispatch Coalescing & Work-Unit Granularity:** Evaluate whether rapid successive label events for the same repo/issue can be coalesced in prompt\_queue.py, or whether the one-unit-per-run rule in prompt\_builder.py has safe cases where adjacent lightweight transitions can execute within a single warm session.  
4. **Scoped Warm-Session Reuse (Evaluate & Decide):** Investigate whether opencode acp supports short-TTL session reuse (session/load) scoped to the same repo/issue within provider cache TTL (\~5 minutes), explicitly weighing quota savings against state-leakage and crash-isolation trade-offs.  
5. **Complementary Lever — Model Routing by Label Class:** Evaluate allowing optional per-label-class model/agent selection (e.g., routing routine gh-issue-tracking:\* scaffolding to a Flash-tier model while reserving flagship models for planning and implementation).

### **Definition of Done (Acceptance Criteria)**

* Baseline telemetry establishes current turn-1 fresh vs. cached token ratios across representative label classes.  
* Selected mitigation(s) measurably increase cache hit ratio or reduce fresh input credits per envelope without breaking per-envelope failure isolation or ACP\_CLONE\_ROOT / SANDBOX\_ENABLED compatibility.  
* Any trade-off around session lifecycle or one-unit-per-run semantics is documented as an explicit ADR/plan update under docs/plans/.

## **Suggested Planning Sequence**

1. **Instrument first:** Verify whether token usage (fresh input, cached input, output) and session/update counts per run are already extractable from ACP\_TRACE\_ROOT / events.jsonl, or add lightweight per-run summary metrics so both problems have a before/after baseline.  
2. **Ship Problem 1 guardrails first:** Bounding runaway loops protects quota immediately with contained changes in config.py, acp\_host.py, and event\_store.py.  
3. **Tackle Problem 2 starting with prefix stability & context hygiene:** Capture cross-session cache hits while keeping cold-session isolation intact before considering deeper session-lifecycle changes.

[image1]: <data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABMAAAAVCAYAAACkCdXRAAABKUlEQVR4XmNgGHlAXl6+D4j/I2FHLGqQ5f8rKCjMRFcDBrKysspASQckhZvQ1QDFPIC4Eyj/FYirQXrQ1aAAoKL9QJwENbATi7wiUFwCXRwrACqsVFFRYYe68A2IjSwPFItG5uME8pBwYoGyf0MNPI+m5iwyHycAKqxBYq+GGvYfJgZ0pSgyHx9gASr8iiwA5F8DaYaFEZA9FcieiKwGKwDGjC1Q8UdkMaDGdKjrakF8IH0ViIOR1WAFIC8C8TZkMSkpKS6g2Bs5OblHDBCX/weyBZHVYAVAhZ+B2BJdXEZGRgXquqNA3IcujxUAFX4yNjZmRRcHAahhoLALQJfDCoCKW9DFYAAodwVkGLo4BgDaFg9UuB6IXwDDIxddHgSAcjlEGTYKBg4AAG+lU49mj8PLAAAAAElFTkSuQmCC>