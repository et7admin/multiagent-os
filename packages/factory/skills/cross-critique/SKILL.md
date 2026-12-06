---
name: cross-critique
description: Run a second round on a contested question by circulating each independent proposal to the other authors and asking for structured pros and cons, then synthesize. Use this skill whenever you have multiple independent proposals or opinions on a contested decision (architecture trade-offs, review disagreements, design choices, competing root-cause theories) and want sharper analysis than you would produce by synthesizing alone.
---

# Cross-Critique

Use this skill to run a second round after several independent agents, reviewers or passes have
each produced a proposal or opinion on the same contested question. Instead of synthesizing
their reports yourself, circulate each proposal to the other authors and ask them to critique
it, with pros and cons, then synthesize the richer set of analyses that results.

## Why this matters

When you generate independent proposals (different models, different angles), each author ends
up with deep context on the question, often deeper than yours, since they did the investigation.
If you jump straight to synthesizing their reports, you are the bottleneck: you can only see the
trade-offs you happen to notice.

Asking the authors to critique each other is what a good lead does when seeking advice: put a
few people with differing perspectives in a room, let them poke holes in each other's reasoning,
and walk away with a far more complete picture than any one of them, or you, would produce
alone. Authors surface failure modes, hidden assumptions and trade-offs that neither you nor the
original proposer flagged.

## When to use it

Use cross-critique when a decision is contested: independent authors produced genuinely
divergent proposals, or the question is subjective enough that reasonable approaches disagree.
Good fits:

- architecture and design trade-offs;
- code review where reviewers reached different conclusions;
- competing root-cause theories for a bug;
- code-structure or API-shape decisions with no single right answer.

Do not bother when the proposals already strongly agree, or when the question has an objective
answer you can verify directly. Critique adds latency and cost, and its value comes from
resolving genuine disagreement.

## Prerequisite: independent proposals first

This skill is the second round. It assumes you already hold N independent proposals. If you do
not yet, generate them first, for example by asking several different models or reviewers the
same question separately. Critically, the first round must be independent: do not let authors
see each other's work during round one, or you lose the diversity that makes round two valuable.

In this factory the natural use is a reviewer and an implementer from different model families
disagreeing about a finding. Run the exchange through the human gate; do not let either side
overrule the other silently.

## How to do it

### 1. Assemble the proposals

Collect each author's proposal. Keep them concise: the core recommendation and its reasoning, not
the full transcript. Label them neutrally (Proposal A, B, C) and, where practical, anonymize
authorship to reduce bias toward whichever model sounds most confident.

### 2. Circulate and ask for structured critique

Where your harness lets you keep the same agents from round one, reuse them: they retain their
context and can critique from a position of understanding. Otherwise give each author the full
text of the proposals. Send each author the other proposals (not their own) and ask for:

- for each alternative, its pros (what it gets right, where it is stronger than their approach)
  and its cons (risks, edge cases, hidden costs, wrong assumptions);
- whether, having seen the alternatives, they would revise their own recommendation, and why;
- a final ranking or recommendation with confidence.

Insist on both pros and cons for each alternative. An honest critique that credits a rival's
strengths is far more useful than a reflexive defense.

### 3. Synthesize

Compare critiques by evidence quality, not vote count. In your answer:

- lead with the recommendation;
- note where the authors converged after seeing each other's work, since convergence in round two
  is a strong signal;
- surface the most incisive cons raised against each option;
- explain why the recommended option survives critique best against the decision criteria;
- call out remaining disagreement, confidence and material unknowns.

## Final answer template

```markdown
## Recommendation
[One or two sentences with the decision.]

## How the critiques shifted things
- [Where authors converged or changed their minds after seeing alternatives]
- [The strongest objection raised, and whether it is decisive]

## Why this option wins
- [Reason grounded in the critiques]

## Remaining risks and unknowns
- [Open question or caveat]
```

## Practical notes

- Keep the critique round read-only unless the underlying task explicitly involves making
  changes.
- If a critique is thin or unsupported, send a focused follow-up to that author rather than
  discarding it.

<!-- Adapted from warpdotdev/common-skills (MIT), skill "cross-critique". See NOTICE. -->
