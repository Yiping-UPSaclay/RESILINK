# ADR-0007 — AI provider and tier routing (D24)
Status: accepted (2026-11-29, decision D24 by the maintainer; proposed 2026-11-16)

**Facts (2026-11-16, rechecked 2026-11-29).** First-party Anthropic `inference_geo` accepts only "us" | "global"
(no EU pin). Google Vertex AI serves Claude with region `eu` (multi-region) through `AnthropicVertex(project_id,
region)`, with the same model ids (`claude-opus-5-5`) and GCP application default credentials. It lacks Batches,
the Files API, Managed Agents, the MCP connector, code execution and server-side refusal fallbacks, but has
everything the lab's agents use: Messages, tool use with strict schemas, adaptive thinking and effort, structured
outputs, prompt caching. Whether a given model is offered in the `eu` region is confirmed when the GCP project is
set up (TBC).

**Decision (D24).** Agents use only the portable feature subset. Routing per tier in `configs/ai/policies.yaml`:

| Tier | Provider | Note |
|---|---|---|
| public | Anthropic API | open data and commune-level aggregates |
| internal | `vertex_eu` only (EU-hosted) | asset-level layers and topology, even when derived from open data |
| restricted | none | never sent to an external model (invariant I4) |

**How it is enforced.**
- A session is capped at the highest tier at or below the user's clearance whose provider is allowed **and set up**.
  Until `GCP_PROJECT` is set, an internal-clearance Copilot session therefore sees public data only, and the panel
  says so; internal data never falls back to another provider.
- The MCP server serves public data by default, because the usual MCP clients (Claude Code, Claude Desktop) run on
  the Anthropic API. `RESILINK_MCP_TIER=internal` is for a client whose model runs on an EU-hosted endpoint;
  `restricted` is refused.
- The eval suites ask about the synthetic territory only (fabricated, no real asset). They run on a data root of
  their own (`data/eval-root`), and only there may internal-tier answers use the public provider
  (`AIPolicy.for_fabricated_data`, which refuses a root holding any real territory).

**Consequences.** The AI features on real internal data need a GCP project with Claude enabled in the EU region
(an institutional account; cost billed by Google). Everything else, including the whole lab with AI off (I7), is
unchanged. Switching provider later is a configuration change, not a code change.
