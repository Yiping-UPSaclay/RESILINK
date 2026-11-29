# ADR-0007 — AI provider and tier routing (D24)
Status: accepted (2026-11-29, decision D24 by the maintainer; proposed 2026-11-16)

**Facts (2026-11-16, rechecked 2026-11-29).** First-party Anthropic `inference_geo` accepts only "us" | "global"
(no EU pin). Google Vertex AI serves Claude with region `eu` (multi-region) through `AnthropicVertex(project_id,
region)`, with the same model ids (`claude-opus-5-5`) and GCP application default credentials. It lacks Batches,
the Files API, Managed Agents, the MCP connector, code execution and server-side refusal fallbacks, but has
everything the lab's agents use: Messages, tool use with strict schemas, adaptive thinking and effort, structured
outputs, prompt caching. Whether a given model is offered in the `eu` region is to be confirmed if it is ever set up.

**Decision (D24).** All the lab's data is open data today, and stakeholder-owned private data is unlikely. Agents use
only the portable feature subset, so the provider stays a configuration choice. Routing in `configs/ai/policies.yaml`:

| Tier | Provider | Note |
|---|---|---|
| public | Anthropic API | open data, commune-level aggregates |
| internal | Anthropic API | asset-level layers and topology, derived from open data |
| restricted | none | never sent to an external model (invariant I4); includes any stakeholder or operator data (imports default to restricted) |

D24 governs the lab's own AI (agents, the Copilot, MCP clients). It does not govern development assistants working on
the repository, whose data is the same open data.

**Kept ready, not used.** A `vertex_eu` provider (Vertex AI, region `eu`) is configured. If private data ever needs an
EU-hosted endpoint, its tier is routed there: a configuration change, no code. A provider that is not set up (for
`vertex_eu`: `GCP_PROJECT`) is never used; sessions are then capped at the highest tier that can be served and the
Copilot panel says which tier is withheld and why. The MCP server serves at most internal data and refuses
`RESILINK_MCP_TIER=restricted`, since every tool result reaches the client's model.

**Consequences.** Nothing changes for the open-data lab. Private data stays out of every external model unless a new
decision routes its tier to an endpoint that is then set up.
