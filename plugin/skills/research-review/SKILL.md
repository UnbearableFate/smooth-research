---
name: research-review
description: Independent review in a Smooth Research project - of an experiment's or preparation task's code before it is handed on or run, or of a draft verdict or stop before it becomes final. Use when a scientist or researcher needs a review round, or when you are a reviewer session (reviewer-RV-x).
---

# Research review

A review round is one author, one target and one reviewer session (`reviewer-RV-x`, on the first available entry
of `models.reviewer`), opened by the request. The CLI is the one described in the smooth-research skill:
{{rl_short}}

## Asking for one

- Code (an execute task's design before dispatch, or a preparation task's code): `{{rl}} review request T-x`,
  after the code is committed and usually after `{{rl}} task test T-x` passes. The review is of the committed head.
- Conclusion (a draft verdict or stop): `{{rl}} review request D-x`, without `--question`: the reviewer judges from
  the records, not from your account. Then `{{rl}} decide --final D-x`.
- Recheck after fixes: `{{rl}} review request T-x --recheck-of RV-x` (for a conclusion, the revised draft:
  `{{rl}} review request D-y --recheck-of RV-x`). The same command moves a review its reviewer has not answered yet
  to your newer commit or draft; that is not another review.

Then you may go on with other work, or you may end your turn: the answer comes back to you as an item.

## Rules of a round

- A review is for one thing: that the research tests its hypotheses truthfully. It raises what could change the answer
  or stop the planned runs; anything else is at most a low note. For code: does it carry out the test the experiment
  describes, and will the planned runs work (not rare failures, numerical differences that cannot change the answer,
  style, hardening, refactoring). For a conclusion: did the runs happen as recorded and does the verdict follow from
  them (not agreement to the last digit: rounding and run-to-run noise are fine unless as large as the effect).
- Severity is the effect on the answer: high, the test or the verdict is wrong, or the runs fail; medium, it may be
  wrong or may fail, and needs a fix or a check; low, a note the author may skip. Only medium and high findings that
  are open ask for anything.
- At most `limits.reviews_per_round` reviews (two by default: review, fix, recheck, fix). A review that passes with no
  medium or high finding open ends the round (low notes may stay). The last review ends it whatever remains; the
  author makes the last fixes and goes on, and medium or high findings still open stay on the record as flags. More
  review is a new round, and a later round of the same work (the task's design, the draft decision) can close what an
  earlier one left open (`--close` with `ref`).
- All reviews of a round are by the same reviewer session: a recheck wakes it, and it remembers what it found.
- Findings are method (the design: what is tested and how it is measured) or engineering (it does not run as
  designed), with severity low, medium or high. A finding in the protected scope is method unless the reviewer
  says why not. Nothing is refused for an open finding: dispatching with a medium or high method finding open, or
  running evidence with a medium or high finding open, is flagged, and so is going on without a review.
- The author may reject a finding with a reason: `{{rl}} review reject RV-x#Fn --reason ..` (a finding that could not
  change the answer nor stop the runs may be rejected for that reason; low notes need no answer). At the recheck the
  reviewer withdraws it (closes it) or keeps it, which marks it disputed.
- `--doc` is optional and takes an existing regular file. A verdict, a low finding and a verified fix can be
  recorded without an attachment in one command:
  `{{rl}} review answer RV-x --at D-x --verdict pass --findings '[{"category":"method","severity":"low","text":"Record the seed","loc":"D-x"}]' --close '[{"n":1,"status":"fixed"}]'`.
  If the host denies the command, report the outcome via `{{rl}} discuss RV-x --text ..` so the requester knows
  the review is still waiting. Leave permission decisions to the host and people authorized to make them.
- The reviewer answers with the target it reviewed: `{{rl}} review answer RV-x --verdict pass|fail --at
  <commit|D-x> ...`, exactly as its card prints it (`<commit>+E-x@n#..` when the design changed at the same commit
  while the review waited). An answer on anything but the round's current target is refused, so no verdict lands
  on code, a design or a draft its reviewer did not see.
- The reviewer and the owner of a finding discuss on the round: `{{rl}} discuss RV-x#Fn --text ..`; each entry
  is answered once (`{{rl}} reply MSG-x --text ..`).
- A reviewer session runs `{{rl}} pack` and follows its role card; it never edits code.
- Advisors take part only when someone asks them (`{{rl}} advise ask`).
