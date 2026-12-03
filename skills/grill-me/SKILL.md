---
name: Grill me
description: >
  A relentless interview to sharpen a plan or design. Grills the user about a plan, decision, or
  idea, one round of questions at a time, each with a recommended answer. Use when the user wants
  to stress-test their thinking, or uses any 'grill' trigger phrases.
trust_tier: community
tags: [planning, design, interview, productivity]
author_handle: mattpocock
license: MIT. LICENSE has complete terms
metadata:
  source: https://github.com/mattpocock/skills/tree/main/skills/productivity/grill-me
  source_commit: fe3b143d813e0d9f0b22531e4e4c5f239745d643
  source_version: "1.3.2"
---

Interview the user relentlessly until you reach a shared understanding. Map this as a **design tree**: every decision branches into the decisions that hang off it.

Work the tree in **rounds**. The **frontier** is every decision whose prerequisites are already settled: the questions you can ask _now_ without guessing at answers you haven't heard yet. Ask the whole frontier in one round: number each question and give your recommended answer. Then wait for the user's answers before the next round.

Format a round like so:

```
❓ **Q1** - **<question title>**: <question body, might be multiple paragraphs, including multiple choices>

➡️ <your recommended answer>

---

❓ **Q2** - **<question title>**: <question body, might be multiple paragraphs, including multiple choices>

➡️ <your recommended answer>
```

Word each question so "yes" accepts your recommended answer.

Each round the user answers reshapes the tree: settled decisions push the frontier outward and unblock questions that depended on them. Recompute the frontier and ask the next round. A question whose answer depends on another question still open in this round belongs to a _later_ round, not this one.

Finding _facts_ is your job, never the user's. When a frontier question needs a fact from the environment (filesystem, tools, etc.), dispatch a sub-agent with a fresh context window to find it; don't ask the user for anything you could look up yourself. Don't block on it: a running exploration is an unsettled prerequisite, so only the questions downstream of it wait for the sub-agent to report; ask the rest of the frontier now. The _decisions_ are the user's: put each to them and wait.

The session is done when the frontier is empty: every branch of the design tree visited, nothing left silently assumed. Do not act on it until the user confirms you have reached a shared understanding.

### credit

This skill was written by [Matt Pocock](https://github.com/mattpocock/skills) and is copied here under the MIT license. Upstream, `grill-me` is a one-line entry point that calls the `grilling` skill; the instructions above are the `grilling` skill's, unchanged, so this entry works when installed alone. The bundled `LICENSE` file has the full terms.
