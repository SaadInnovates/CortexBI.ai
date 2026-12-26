# 0003. The AI writes about numbers it never computes

- Status: Accepted
- Date: December 2026

## Context

People act on the numbers an analytics tool shows them. Language models are fluent and confident, and they sometimes produce figures that look right and aren't: a rounded total, a percentage change worked out wrongly, a number from another part of the prompt. A summary that is wrong one time in fifty still destroys trust in the other forty-nine.

## Decision

Split the work so the model never produces a number on its own:

1. **Deterministic analytics compute every figure.** `cortexbi_core.analytics` builds an `AnalysisResult` and registers each figure as a fact with a stable ID, such as `kpi.total.revenue`.
2. **The model writes with placeholders.** It writes numbers as `{fact:<id>}` and must cite facts for every claim and recommendation. The placeholders are filled from the fact registry, not by the model.
3. **A grounding check rejects bad drafts.** `check_grounding` in `agents/narrative.py` fails a draft that cites unknown facts, makes a claim citing nothing, or contains any literal number that isn't a cited fact's value or part of a cited fact's label.
4. **One retry, then a safe fallback.** The model gets one revision, with the violations as feedback. If that also fails, or the provider errors, the run uses a template narrative built from the same facts. A run always ends with a correct summary.
5. **Every number shows its source.** In the interface, each number is a button that opens its exact value and the fact it came from. Those are the dotted underlines on the run page.

The same rule holds for chat: answers come from query results (see [0004](0004-chat-reads-data-through-read-only-sql.md)), not from the model's memory.

## Consequences

- The written summary can't drift from the computed results, and the end-to-end tests check this by opening a number's source.
- Summaries are a little less free-flowing, because the model must cite instead of paraphrase.
- Running with `LLM_PROVIDER=none` still gives a complete, correct summary from the template. The end-to-end tests in CI run that way, with no AI keys.
- Each new kind of analysis has to register its figures as facts before the model can mention them.

## Alternatives considered

- **Let the model read the results and write freely, then spot-check.** Faster to build, but spot checks miss things and the failure is silent.
- **No AI narrative at all.** Safe, but loses the plain-language explanation that makes the product useful to people who don't read charts for a living.
