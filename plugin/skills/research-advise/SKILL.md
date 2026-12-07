---
name: research-advise
description: Consult the configured advisors at a research bottleneck in a Smooth Research project - when valid tests cannot separate the key explanations, several distinct changes gave no new information, a mechanism works in isolation but fails in the model, new literature changes the value of a route, or before a large cost step. Not for a known code bug. Also for an advisor session (advisor-AD-x).
---

# Research advice

The CLI is the one described in the smooth-research skill: {{rl_short}}

- A scientist at a bottleneck asks: `{{rl}} advise ask --question "<what you cannot decide, what you tried>"`.
  The command opens an advisor session (`advisor-AD-x`, the first available entry of `models.advisor`) that sees
  the hypothesis, its evidence and decisions through its pack. The scientist goes on with other work or ends its
  turn; the answer comes back as an item. The scientist weighs it and decides. Advice is not a decision and is
  never cited as evidence.
- `--routes H1,H-3` (or `all`) names the routes the question is about: the advisor's pack then lists their stages,
  verdicts, evidence and experiments (`{{rl}} hypothesis evidence` prints the same account). A scientist that names
  none asks about its own route. The answer also goes to the scientist of each route being tested: its stages are
  theirs to adopt (`{{rl}} guide ask-advisor`).
- An advisor session runs `{{rl}} pack`, writes its answer to a file and records it: `{{rl}} advise answer AD-x
  --doc <file>`. It assesses the state and the evidence, names the bottleneck, proposes at most three
  mechanism-distinct routes and may challenge the scientist's reading. On routes it explains why tests passed or
  failed and proposes stages and main hypotheses; it records none of them.
- Advisors take part only when asked: review rounds do not go to them.
