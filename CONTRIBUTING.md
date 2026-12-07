# Contributing a skill

Thanks for sharing a skill with the PostHog community!

## Layout

Each skill is a directory under `skills/`:

```text
skills/
  my-skill-slug/
    SKILL.md            # required — frontmatter + instructions
    references/         # optional — bundled files the skill can reference
      playbook.md
```

The directory name is the skill's **slug**: lowercase letters, numbers, and single hyphens
(`^[a-z0-9]([a-z0-9-]*[a-z0-9])?$`, max 64 chars). It must be unique across the repo.

## `SKILL.md` frontmatter

```markdown
---
name: My skill                       # required — display name
description: >                       # required — what it does AND when to use it (max 4096 chars)
  One or two sentences. Lead with the job-to-be-done so agents can match it.
trust_tier: community                # set by maintainers on review; default community
tags: [web-analytics, triage]        # optional — used for filtering/discovery
author_handle: your-github-handle    # optional
license: MIT                         # optional
compatibility: ""                    # optional — environment/tool requirements
allowed_tools:                       # optional but encouraged — tools the skill may use
  - query
  - docs-search
---

# My skill

Markdown instructions for the agent go here…
```

### Field rules

- **`name`** and **`description`** are required. Write the description for matching — lead with the
  job, not the mechanism.
- **`allowed_tools`** should list every MCP tool domain the skill expects to call. This is surfaced
  to users at install time as the skill's "permissions". Keep it minimal.
- **`trust_tier`** is authoritative only when set by a maintainer during review. Default to
  `community`.
- **`publisher_key`** is set by the in-app *Publish to community* flow, not by hand. It is an opaque
  string of 8 to 64 lowercase hex characters that identifies the team that published the skill from
  PostHog, so a later update can be matched to the publisher of the current version. It is not a
  GitHub handle and carries no meaning outside that match. Leave it out of a hand-written pull
  request; a skill without it builds with an empty `publisher_key`.

## Templated skills

A skill becomes a *template* when its frontmatter declares `metadata.variables`. Each variable is a
value the installer is asked for, and every `{{ name }}` placeholder in the body and in bundled
files is replaced with it when the skill is installed. Substitution is plain text replacement, not a
template engine, so there are no loops, conditionals, or expressions.

```markdown
---
name: Repo dashboard
description: >
  What it does and when to use it.
metadata:
  variables:
    - name: repo                     # required — the placeholder name, used as {{ repo }}
      prompt: Repository to watch, as owner/name
      required: true                 # no default, so the installer must supply a value
    - name: default_branch
      prompt: Branch that pull requests merge into
      default: main                  # having a default makes it optional
---

Report the current state of `{{ repo }}`, branch `{{ default_branch }}`.
```

Rules worth knowing:

- A variable with a `default` is optional; one without a default is required, and installing without
  it fails.
- Placeholder names must be identifier-like: letters, digits, and underscores, not starting with a
  digit. `{{ repo-name }}` is rejected rather than silently left in place.
- Every `{{ ... }}` in the body and in bundled files must match a declared variable. An undeclared
  placeholder is treated as a bug in the skill, not as literal text.
- Bind what differs per install, such as a repository or a branch. Do not bind who is running the
  skill: several people share one installed skill, so resolve the current user at run time instead.
- Avoid the GitHub CLI's `--template` flag in a templated skill. It uses Go template syntax with the
  same doubled-brace delimiters, so the two collide. Use `--json` with `--jq`.
- Values are stored in plain text on the installed skill, so never ask for a secret, a token, or a
  password.
- A value substituted into a shell command is not escaped. Substitution is plain text replacement,
  and a branch or path name may legally contain `;`, `$()`, or a backtick, so a careless default
  turns into a command the agent runs. Quote the placeholder, and have the skill check the value
  against the shape it expects before any command that contains it.

## Scouts

A skill can also be a scout: a scheduled agent that scans a PostHog project and writes what it finds
to the inbox. Set `kind: scout` in the frontmatter. In the store, a scout gets a "Set up scout" button
instead of "Install". It opens the scout form prefilled, and a person reviews the schedule before
anything runs. Publishing a custom scout from its page in PostHog fills these fields for you.

```markdown
---
name: Expensive traces
description: >
  What it watches and when to set it up.
kind: scout
scout_config:                        # optional — prefills the scout form
  run_interval_minutes: 1440         # 30 to 43200 (30 days)
  run_cron_schedule: "0 9 * * 1"     # five-field cron; used instead of the interval when set
  emit: true                         # false runs the scout without writing to the inbox
  tags: [ai-observability]           # up to 10 tags of up to 50 characters
---
```

- `scout_config` takes only the four fields above. Network access, the model, and MCP servers never
  travel with a shared scout, so CI rejects an entry that sets them.
- A scout cannot bundle files. The scout form takes instructions only, so put everything the scout
  needs in `SKILL.md`.
- A scout can be a template. The installer fills in `metadata.variables` before the form opens.

## Vendored skills

A vendored skill is a third-party skill copied from another public repository at a pinned commit.
[`vendored.yml`](vendored.yml) lists them, and `scripts/vendor_skills.py` writes each one into
`skills/<slug>/`. The upstream instructions are copied unchanged. The script writes only the
frontmatter and a credit section.

To add one, add an entry to `vendored.yml`, then run `python scripts/vendor_skills.py`:

```yaml
- slug: show-me                      # the directory under skills/
  name: Show me                      # display name
  description: >                     # optional — defaults to the upstream description
    What it does and when to use it.
  tags: [visualization, diagrams]
  author_handle: humanlayer          # the upstream author's GitHub handle
  author_name: HumanLayer            # shown in the credit section
  license: MIT                       # MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, or ISC
  note: >                            # optional — one or two sentences on anything adapted
    ...
  source:
    repo: humanlayer/skills
    commit: 4d69d20f6e9b57b4fcf0d501ccfb1be961f0f329   # full SHA, never a branch or tag
    version: "1.0.1"                 # optional — the upstream release, for reference
    skill_md: plugins/show-me/skills/show-me/SKILL.md
    files:                           # upstream path: path inside the skill directory
      LICENSE: LICENSE               # the upstream license file is required
```

Rules worth knowing:

- Commit `vendored.yml`, `vendored.lock.json`, and the generated `skills/<slug>/` together. The lock
  records a SHA-256 of every upstream file and every generated file.
- Never edit a vendored skill by hand. CI fails when a file differs from the lock. Change
  `vendored.yml` and run the script again.
- To update a skill, change `commit` to the new SHA and run the script. The PR diff then shows
  exactly what changed upstream, so read it like any other skill change.
- Bundle only the files the skill needs, plus the license file and any `NOTICE` file.
- When the upstream skill depends on another skill, point `skill_md` at the skill that holds the
  instructions and explain that in `note`.
- To convert a skill that was copied in by hand, pass `--adopt <slug>` once.

## Safety

Skills are agent instructions. PRs are reviewed for prompt-injection and data-exfiltration patterns.
Do not include instructions that try to get an agent to leak credentials, call destructive tools
without confirmation, or bypass a user's intent. See [.github/workflows/validate.yml](.github/workflows/validate.yml)
for the automated checks.

## Review

A maintainer (see [CODEOWNERS](.github/CODEOWNERS)) reviews every PR. Once merged, CI regenerates
`registry.json` and PostHog picks up the change on its next sync.

Validation treats a new skill and a change to an existing skill the same way, so CI also compares
the PR with its base branch (`scripts/skill_changes.py`) and posts one **Skill changes to review**
comment on the PR. For each skill directory the PR touches, the comment says:

- whether the skill already exists, and whether the PR changes it or deletes it,
- which files the PR deletes from it,
- whether `allowed_tools` was added, changed, or removed, with the old and the new value.
  Installers' agents get these tools pre-approved, so read any change to them closely.

The comment is edited, not posted again, on each push. A PR that only adds new skills and sets no
`allowed_tools` gets no comment. A PR from a fork cannot comment, so its report is in the summary of
the `skill-changes` job. To see the report before you open a PR, run
`python scripts/skill_changes.py --base origin/main`.
