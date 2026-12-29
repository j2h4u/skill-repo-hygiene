---
name: repo-hygiene
description: Comprehensive repository hygiene audit AND remediation, in three layers - project QA tooling (git & sync, GitHub control-plane, quality gates, design audits, delivery, meta), agent traces (/tmp, tmux, session dirs), and system residue (root-owned junk via sudo). Run on any repo/project. Use when the user asks "проверь гигиену", "repo hygiene", "что не закрыто", "все ли процедуры проведены", "github sweep", "проверь github", "глянь upstream", "нет ли свежего в upstream", "почисти мусор", "почисти tmp", "синхронизируй с шаблоном", "template sync" or similar.
---

# Repository Hygiene Audit

Run this checklist on any repository. React to findings per standing policies (below),
report actionable deltas — not inventories.

## Layers

| Layer | Scope | What |
|---|---|---|
| **A. Project & QA tooling** | per-repo | six groups: A1 git & sync, A2 GitHub control-plane, A3 quality gates, A4 design audits, A5 delivery, A6 meta |
| **B. Agent traces** | machine-wide, user-owned | /tmp garbage, tmux windows, session dirs, worktrees, mutants |
| **C. System residue** | host, root-owned / foreign-uid | junk that needs sudo — deleted too, via the sudo protocol |

Trigger routing: "проверь гигиену" → all layers. "github sweep" / "проверь github" → A2.
"глянь upstream" → A1.2. "почисти мусор" / "почисти tmp" → B (+C for root items).
"синхронизируй с шаблоном" → A6.2.

## Posture: react, don't just report

The audit is not a survey. Each finding gets an action:

| Finding | Standing policy |
|---|---|
| Dependabot PR, checks green | Inspect provenance/diff/current-head checks → **merge immediately** |
| Bot PR (Dependabot, release-please) with **red** checks | Do not merge. Read the failing job: on these repositories it is usually a pin of the repo that the bump must move too (an exact tool version, a text contract, a budget). Fix forward in a replacement PR that carries the bump **and** the pin; close the bot's PR with a pointer. A major jump, or a breakage that is not a pin → ask operator |
| A check declined by the owner in the repo's `AGENTS.md` (e.g. «мутационное не запускаем») | Read `AGENTS.md` before A3. Honour it: report the check as *declined by the owner's decision, date …*, never as a gap, and do not run it |
| Release-please PR | **Merge** (this cuts the release) — an open release PR is an unfinished merge: close it in the same move as the merges that caused it, then deploy. Never report it as "waiting" |
| Action runs `action_required` from bots | Approve via `gh api -X POST repos/<repo>/actions/runs/<id>/approve` (no `gh run approve` in this gh), then wait |
| Red CI on main | Investigate and fix before anything else |
| Agent-trace garbage (tmp, tmux, mutants) | **Delete**, report what was deleted |
| Root-owned junk (Layer C) | **Delete too** — via the sudo tmux protocol (operator types password) |
| Deploy drift (container ≠ HEAD) | **Rebuild** container, verify health |
| Mutation survivors | Ratchet to zero (tests or `# pragma: no mutate` for equivalents) |
| Major version jump in a working pin | Ask operator (only safe-minor/batch merges are automatic) |
| Exposed secret alert | Ask operator urgently (rotation is irreversible) |
| `enable_*` suggestions on private free-plan repo | Check plan limits first; often impossible → document as intentional divergence |

Ask only for: destructive/irreversible actions, major jumps, secrets. Everything else — act,
then report one line per action taken.

**Safe merge loop (binding).** A merge is done only when every check passed and
the container runs the result:

```bash
# 1. approve bot runs, then WAIT: queued and pending both mean "not finished"
gh api -X POST repos/<repo>/actions/runs/<id>/approve
until [ "$(gh pr checks <n> 2>/dev/null | grep -cE 'pending|queued|in_progress')" = 0 ]; do sleep 15; done
# 2. merge ONLY when nothing is left except pass/skipping
gh pr checks <n> | grep -vE '\s(pass|skipping)\s' && echo "NOT READY — do not merge" || gh pr merge <n> --squash --delete-branch
# 3. finish: pull → rebuild → verify version and health → sweep clean
```

Merging early cancels the PR run and leaves `fail` rows that are only
cancellations; confirm on the main commit's CI before deploying.

**A repository with the template's release flow does not use this loop.** When
`just release PR BRANCH` exists, run it instead: it stands the branch on the
current main, waits for the checks of that head, checks the surface and the text
contract, merges, verifies main with the whole gate and publishes. The loop above
is for repositories without it.

A full audit includes remediation within the authorized scope. Keep working
through findings you can resolve and verify. Treat a partial report as progress
and continue with independent work while any decision is pending.

## Parallel execution (orchestrator pattern)

Layers are independent — dispatch check-subagents concurrently, consolidate,
then remediate serialized. Use for a FULL audit (≥4 groups in scope);
for 1–3 groups run inline — subagent overhead exceeds the savings.

### Phase 1 — parallel checks (dispatch all at once, `subagent` tool)

| Agent | Type | Scope | Mode |
|---|---|---|---|
| `github` | explore | A2 sweep + A5.1 release status | report-only |
| `git` | explore | A1.1 local git (worktrees/divergence) + A1.2 upstream | report-only; branch verdicts come from the sweep, don't duplicate |
| `gates` | general | A3.1 + A3.2 (the gates write caches and build an image — an `explore` agent cannot run them) | runs the gates, reports their lines, changes nothing else |
| `audits` | explore | A4.1–A4.3 checklists | report-only |
| `delivery` | explore | A5.2 deploy drift + health probe | report-only |
| `meta` | explore | A6.1 docs + A6.2a template diff | report-only |
| `traces` | general | B1 /tmp + B2 tmux + B3 repo artifacts | check AND act (delete garbage, kill windows) — pastes B1 verdict rules |

Each prompt must contain: the group's checklist + verdict rules + this return contract —
`table fragment (per Report format rows) | actions taken | root-list (traces only) | ask-list`.

### Phase 2 — orchestrator consolidation

Merge fragments into the final report table. Dedupe: A2 sweep already includes CI runs,
open PRs and latest release — drop what A5.1 re-queried. Actions from `traces` are already done.

### Phase 3 — serialized remediation (ONE executor, never parallel)

| Step | Executor | Notes |
|---|---|---|
| GitHub actions (approve runs, merge PRs) | orchestrator or ONE general agent | two agents merging/pushing to the same repo collide |
| Deploy rebuild + health verify | orchestrator | after merges, so the image includes them |
| A3.3 mutation | background shell (the template's `check-mutation`) | **exclusive lock**: mutmut rewrites src in place — nothing else may touch the repo workdir while it runs; start only after Phase 1 agents finished |
| C sudo pass | orchestrator only | collect root-list from `traces` report → tmux window → operator password (subagents never run the sudo pass) |

### Conflict rules

- Mutation (A3.3) never concurrent with anything reading src/ (gates, audits) — mutmut
  swaps source files mid-run
- Remediation touching the remote (push, merge, approve) is single-agent
- `traces` deletions are safe concurrent with all read-only agents
- Gates agent and mutation share caches (.pytest_cache, .coverage) — another reason
  mutation waits for Phase 1

---

# Layer A — Project & QA tooling (per-repo)

Six groups. Each is an independent audit target with its own improvement list:

| # | Group | Nature | Cadence |
|---|---|---|---|
| A1 | Git & sync | repo history state | every check |
| A2 | GitHub control-plane | external platform state | every check |
| A3 | Quality gates | automated, binary | every change |
| A4 | Design audits | skill-driven reviews → improvement backlogs | per milestone |
| A5 | Delivery | release & deploy lifecycle | per release / deploy |
| A6 | Meta | knowledge & tooling governance | periodically |

## A1. Git & sync

### A1.1 Local git

```bash
git status --short                       # uncommitted changes
git worktree list                        # stray worktrees
git rev-list --left-right --count HEAD...@{upstream}  # unpushed/unpulled
```

- Uncommitted changes → report (may be operator's work — do not stash blindly)
- Ahead of upstream → push; behind → pull

#### A1.1a Branch audit (agents spawn branches and forget them)

**Deterministic source: the sweep script.** `scripts/github-sweep` of this skill inventories every
branch (remote via API, local-only via git) with verdicts — the agent reads them, never
assembles by hand:

```bash
python3 <skill>/scripts/github-sweep [owner/repo] | grep -E 'branches'
```

Output contract:
- `INFO: branches inventory ... total=N;tracked=X;merged_leftovers=Y` — the census
- `EXCEPTION: branches <name> ... action=delete_merged_branch reason=ahead=0;...` —
  fully merged, forgotten leftover → **delete** (`git push origin --delete <name>`)
- `EXCEPTION: branches <name> ... action=review_abandoned_branch reason=ahead=N;age=Xd;last=<subject>` —
  unmerged work with no open PR → surface to operator with the `last=` subject line:
  rescue (open PR) or discard; local-only branches show `local_only` and are **never
  deleted silently**
- `INFO: branches <name> state=tracked detail=pr#N` — open PR exists → A2 flow handles it

Report per non-main branch: `name | local/remote/both | age | ahead | PR state | verdict`.
End state of any audit: **no unexplained branches** — every one is merged, deleted,
or explicitly surfaced.

### A1.2 Upstream sync (forks)

For repos with an `upstream` remote (forks tracking an original):

```bash
git remote -v | grep upstream || echo "not a fork"
git fetch upstream --quiet
git rev-list --count HEAD..upstream/main   # commits behind
git log --oneline HEAD..upstream/main | head -15
```

- Behind 0 → report clean
- Behind > 0 → summarize what's new (features vs fixes vs breaking), then per repo policy:
  - a fork with a written sync policy (its `AGENTS.md`: the branch that carries the local
    fixes, the rebuild after the merge) follows it
  - **other forks**: sync fork (`git merge upstream/main` → push origin), or report the
    delta and ask if the operator wants to sync now
- Upstream deleted/renamed → report, suggest removing the stale remote

## A2. GitHub control-plane

Baseline: the sweep script of this skill, `scripts/github-sweep` — read-only, covers
PRs (+reviews/checks), Actions runs, code-scanning/Dependabot/secret-scanning alerts,
security config, rulesets, releases, deployments, and local git divergence in one
pass. It needs `gh` signed in; 75 tests hold it (`python -m pytest tests`).

```bash
python3 <skill>/scripts/github-sweep [owner/repo]            # repo arg optional, defaults to cwd
python3 <skill>/scripts/github-sweep --free-plan-owner <login> --ignore-file <path> owner/repo
```

- `--free-plan-owner` (repeatable; else `GITHUB_SWEEP_FREE_PLAN_OWNERS`, comma-separated):
  the owners whose private repositories run on the GitHub Free plan — there the
  GHAS-gated features (code scanning, secret scanning) cannot be enabled, and their
  403 is reported as *plan-gated*, not as blocked access. Declare them on the host
  once — a wrapper that carries the values of the host is the usual way.
- `--ignore-file` (else `GITHUB_SWEEP_IGNORE_FILE`, else `github-audit-ignore.txt`
  beside the script): repositories the sweep leaves alone, one `owner/repo` a line,
  `#` for comments — retired projects, ones not to be audited.

Output protocol:
- `SWEEP: clean|action_required|blocked` — overall verdict
- `INFO:` lines — state, not findings; don't act on them
- `EXCEPTION:` lines — each has `action=<verb>`; map to the posture table above

Reaction map for `action=` values:

| action= | Reaction |
|---|---|
| `review_dependency_pr` (dependabot) | Inspect diff + head checks → merge; watch for major jumps |
| `review_automation_pr` (release-please) | Verify release notes → merge to cut release |
| `review_or_merge_pr` (human PR) | Review per PR guidelines; merge if checks green |
| `approve_or_repair_actions` | Approve (see posture table) for bot runs; fix real failures |
| `repair_actions_failure` | Read logs, fix, push |
| `triage_codeql_alert` / `triage_code_scanning_alert` (any scanner: CodeQL, osv-scanner) / `triage_dependabot_alert` | Fix the dependency or dismiss with reason |
| `rotate_exposed_secret` | Stop; ask operator immediately |
| `enable_secret_scanning` / `enable_dependabot_alerts` / … | On private free-plan repos these are plan-gated — verify with `gh api repos/<repo>` plan info before claiming they're fixable; document as intentional divergence when not |
| `restore_read_access` | Distinguish HTTP 403 "not enabled" from real auth loss; the former is a config gap, not broken `gh` |
| `delete_merged_branch` | Branch fully in main or squash-merged (`merged_pr=#N`), no open PR → `git push origin --delete <name>` (local-only `local/<name>` → `git branch -d <name>`; stale local tracking refs: `git fetch --prune`) |
| `review_abandoned_branch` | Unmerged work, no open PR (`closed_pr=#N` if a PR was closed unmerged) → surface to operator with the `last=` subject; `local_only` branches never deleted silently |
| `resume_dependabot_security_updates` | GitHub paused security updates (typically after inactivity); PUT alone leaves `paused=true` — reset with `DELETE` then `PUT` on `repos/<repo>/automated-security-fixes` and verify `paused=false` |

Coverage marker: `INFO: pull_requests open ... complete=true` → do NOT re-run
`gh pr list` (duplicate call). Supplement with direct `gh` only for concrete gaps.

## A3. Quality gates (automated, binary)

Fail = fix code, never thresholds. All must be green before merge/deploy.

Before any gate: read the repository's `AGENTS.md`. A check the owner declined
there («мутационное — не запускаем: решение владельца …») is reported as declined
with that date — not run, not a finding.

### A3.1 Static gates

The names of the recipes are the template's: the projects move to one Justfile,
and the template is the source of truth of the names. Read its list, never type
the names from memory:

```bash
TOP="$(git rev-parse --show-toplevel)"                       # ~/repos/<account>/<repo>
TEMPLATE="$(dirname "$(dirname "$TOP")")/$(basename "$(dirname "$TOP")")/python-docker-service-template"
grep -oE '^[a-z][a-z0-9_-]*(:| [a-z*])' "$TEMPLATE/Justfile" | sed 's/[: ]//' | sort
just gate-static
```

A project not yet on the unified names (a recipe of the template absent, the
same gate under another name): find the equivalent by the recipe's body or by
the project's `AGENTS.md` («Проверка»), run it, write the mapping into the report,
and record the naming gap under A6.2a. No Justfile at all → check what quality
tooling exists (Makefile, tox, etc.).

### A3.2 CRAP gate

```bash
just gate-crap      # inside just gate-full
just gate-full      # the whole gate: static, CRAP, integration, smoke
```

### A3.3 Mutation testing (if mutmut configured)

```bash
grep -q '\[tool.mutmut\]' pyproject.toml && echo "configured"
just check-mutation   # long — run in background, never in tmux
```

- Not run since last src/ change → stale, re-run — unless declined in `AGENTS.md`
- Survivors > 0 → triage: exact-message tests, persistence tests, or
  `# pragma: no mutate` (bare token) for runtime-equivalent mutants
  (encoding strings, `cast()` first arg)

## A4. Design audits (skill-driven, produce improvement lists)

Episodic reviews unlike A3's always-on gates: each yields a findings list that
feeds the punch list. Re-run per major milestone or when the code shape changes.

### A4.1 FSM audit (`@implicit-fsm`)

- Code has state machines (lifecycles, connections, sessions) → flag if never audited
- Audit output: dispositions (terminal states, impossible cycles) — verify all closed

### A4.2 Stratified design (`@stratified-design`)

- Layers enforced by tach.toml + import-linter contracts?
- Missing enforcement → flag; violations → fix imports, not the contracts

### A4.3 MCP design audit (`@mcp-server-design`)

- Is this an MCP server (mcp dependency, MCPServer import, registered tools)?
- Checklist: titles on every tool, annotations (readOnlyHint, destructiveHint,
  idempotentHint, openWorldHint), outputSchema + structuredContent, LLM-oriented
  descriptions, no thin API wrappers
- Not audited → run the audit checklist now

## A5. Delivery (release & deploy lifecycle)

### A5.1 Release/tag status

```bash
gh release list --limit 1 2>/dev/null
git describe --tags --abbrev=0 2>/dev/null
git log --oneline $(git describe --tags --abbrev=0)..HEAD | wc -l
```

- Many commits since last tag → release-please should have a PR open (check A2);
  if not, trigger it
- Release PR open with green checks → merge (posture table)

### A5.2 Deploy sync (if Docker deployment exists)

Probe the REAL installed code, not paths that may not exist in the container.
An empty `__init__.py` md5-matches from nothing — false green.

```bash
# 1. Compare a meaningful module of the installed package vs src
docker exec <container> md5sum /app/.venv/lib/python*/site-packages/<module>/server.py
md5sum src/<module>/server.py
# (more robust: md5sum all .py in site-packages/<module>/ vs src/<module>/)

# 2. Embedded version must match pyproject after a release
docker exec <container> python -c "from importlib.metadata import version; print(version('<pkg>'))"

# 3. Health probe — service must actually answer
curl -s -m 5 <endpoint> | head -c 100
```

- Mismatch → rebuild: `docker compose -f <compose> up -d --build`, then re-probe
- All three green → deployed == HEAD

## A6. Meta (knowledge & tooling governance)

### A6.1 Documentation

- Project-level: README claims still true? AGENTS.md commands still work?
- The host's own documentation — its `AGENTS.md` says what to lint and how

### A6.2 Template sync (bidirectional)

Reference template: the Python service template of the same account,
`python-docker-service-template`, beside the project under the two-level layout
`~/repos/<account>/<repo>` ("template").

Trigger: "синхронизируй с шаблоном", "template sync", "сравни с шаблоном", or automatically
when the full audit reaches this section.

#### A6.2a. Template → Project (pull best practices)

Classify each difference:

| Classification | Meaning | Action |
|---|---|---|
| **template-ahead** | Template has a practice the project lacks | Pull it in |
| **intentional-divergence** | Project deliberately differs (visible in the A6.2a diff; a one-line README note suffices) | Verify the note exists |
| **outdated-in-both** | Both behind current best practices | Research + update both |
| **project-specific** | Difference is project-specific, not tooling | Skip |

```bash
# the layout ~/repos/<account>/<repo>: the template sits beside the project
TOP="$(git -C <target repo> rev-parse --show-toplevel)"
TEMPLATE="$(dirname "$(dirname "$TOP")")/$(basename "$(dirname "$TOP")")/python-docker-service-template"
PROJECT="$TOP"

# What moved since the project's last parity pass — the date is the template's
# pin in the project's AGENTS.md («Шаблон»): classify those differences in full;
# for every other one verify only that a written outcome exists, and list the
# ones without one
PARITY_SINCE=<the date of the template pin in the project's AGENTS.md>
git -C "$TEMPLATE" log --oneline --since="$PARITY_SINCE" | head -20

for f in pyproject.toml Justfile tach.toml .gitignore .dockerignore \
         .github/dependabot.yml .github/workflows/ci.yml; do
    diff "$TEMPLATE/$f" "$PROJECT/$f" >/dev/null 2>&1 || echo "DIFFERS: $f"
done

# Recipes present in template but missing in project
grep -oE '^[a-z][a-z0-9_-]*:' "$TEMPLATE/Justfile" | sort > /tmp/t_recipes.txt
grep -oE '^[a-z][a-z0-9_-]*:' "$PROJECT/Justfile" 2>/dev/null | sort > /tmp/p_recipes.txt
comm -23 /tmp/t_recipes.txt /tmp/p_recipes.txt
```

Key pyproject.toml sections to compare: `[tool.ruff.lint]`, `[tool.basedpyright]`
(typeCheckingMode, reportAny), `[tool.pytest.ini_options]`, `[tool.coverage]`,
`[tool.deptry]`, `[tool.vulture]`, `[tool.mutmut]`, `[dependency-groups]`.

Follow the recipe and CI call chains in both repositories to see which checks
actually run and which failures propagate. Compare their effective scope,
thresholds, skipped cases, and automation. Use the current template as the
inventory. Include independent Radon CC and CRAP thresholds, Tach and
import-linter, test typing, dependency checks, mutation testing, clone and
suppression checks, and installed-package smoke. Ruff C901 and Radon CC
measure complexity differently. A smoke test that skips on a developer-specific
interpreter path leaves the installed-package check unverified.

For each missing or weaker check, record the template reference and the local
evidence, then assign one outcome:

- **Adopt**: apply the relevant part of the template, run the new check through
  its real entry point, and verify its failure status reaches the calling gate.
  Commit and publish verified changes according to the project's authorized
  delivery workflow.
- **Equivalent**: name the local check and show that it enforces the same rule
  over the same scope.
- **Inapplicable or intentional divergence**: name the missing prerequisite
  or explicit project decision, explain which guarantee is omitted, and
  document it in the project. For Tach and import-linter, show the actual
  module boundaries and allowed import directions before deciding. Project
  size alone is insufficient to justify skipping a check.
- **Blocked or explicitly deferred**: give the concrete blocker or agreed
  reason to defer, the remaining risk, and the next action. Track applicable
  unfinished work in the project's tracker when available and authorized.

Close A6.2 only after each difference has an outcome backed by evidence.
If applicable work remains, report A6.2 as partial and continue with the
unblocked items. A clean GitHub sweep covers A2 only.

#### A6.2b. Project → Template (push improvements)

When a project has BETTER tooling: verify it's been green ≥1 week and is not
project-specific → copy to template (genericize paths), run template's own gates,
commit `chore: sync from <project> — <what improved>`.

Criteria: generic, catches real bugs, validated in production, acceptable cost.

#### A6.2c. Automation hook (future)

Walk every repo under the account's directory of the layout, run A6.2a for each, aggregate a sync plan.
Skill handles one repo at a time; an automation agent would loop this section.

---

# Layer B — Agent traces (machine-wide, user-owned)

Agents leave traces: experiment workdirs, probe outputs, finished tmux windows,
worktrees, session snapshots. All user-owned — no sudo needed.

### B1. /tmp sweep (RAM-backed garbage from past sessions)

`/tmp` is tmpfs — every byte lives in RAM. Past agent sessions leave experiment
workdirs, scraped dumps, probe outputs, lock leftovers. This is not investigation
work: an age-sorted listing is enough to verdict most entries at a glance.

**Inventory (always run first):**

```bash
df -h /tmp | tail -1                              # how much RAM tmpfs holds
ls -lat /tmp | head -40                           # age-sorted (newest first)
du -sh /tmp/* /tmp/.[!.]* 2>/dev/null | sort -rh | head -15  # heavyweights
```

**Verdict rules:**

Protected — never delete:
- `systemd-private-*` (running services' private tmp: logind, polkit, exim4, …)
- `.X11-unix`, `.ICE-unix`, `.font-unix`, `.XIM-unix` (session sockets)
- Dot-prefixed `.so` / memfd files (`.*.so`) — memory mappings of RUNNING processes;
  check `lsof <file>` before even considering
- Active harness/daemon dirs: `opencode/` (while an opencode session runs),
  `claude-<uid>/` (same for Claude Code), `codex-daemon-*`, `codex-bwrap-*`,
  `tmux-*`, `ssh-*`, `alloy-textfile/`, `etserver*` — verify with `pgrep -f <name>`
  if the daemon might be down; then it's deletable
- `pytest-of-<user>/` — pytest self-cleans (keeps last 3 runs); leave alone unless huge

Delete on sight (age ≥1 day, clearly not tied to a running process):
- Experiment outputs: `*.log`, `*.out`, `*.done`, probe `*.txt`/`*.json`,
  scraped `*.html`/`*.html.txt`
- Zero-size stale locks: `uv-*.lock`, `uv-setuptools-*.lock` older than a day
- One-off report/checkpoint files: `*-checkpoint.md`, `*-report.md`, `*-final.json`
  (e.g. `tg-*.json` dumps from finished debugging sessions)
- Experiment workdirs (named after the task, not a service) — if no process holds
  them (`lsof +D /tmp/<dir>` empty) and the task is done

Big accumulators — clean inside, not the whole dir:
- `claude-1000/` holds per-session shell snapshots; delete session subdirs whose
  mtime is older than ~3 days (the active session's subdir stays — verify with `pgrep`)
- `node-compile-cache/`, `/tmp/opencode/` subdirs — only old files, never live ones

**Root-owned entries → Layer C** (sudo protocol below), don't skip them:
collect into a list during the sweep.

**Ambiguity → check, don't guess:** `lsof +D /tmp/<entry>` (no open handles → safe),
`pgrep -af <name>` (no process → safe). Still ambiguous → ask operator, one line.

**Subagent protocol (when listing >30 entries or main context is busy):**
dispatch a general subagent with this exact brief:
1. Run the three inventory commands above
2. Apply the verdict rules (paste them into the prompt)
3. For each entry older than 1 day: table `path | age | size | verdict (delete/keep/root/ask) | why`
4. Delete only the unambiguous user-owned ones (`rm -rf`, no sudo).
   Root-owned items → collect exact paths, report them for the main agent's sudo pass
5. Report: deleted list + freed RAM (`df -h /tmp` before/after) + root-list + ask-list

**After cleanup:** re-run `df -h /tmp | tail -1` and report freed RAM.

### B2. tmux windows

```bash
tmux list-windows -F '#{window_name} #{window_active} #{window_panes}'
```

- Finished longrun/mutation/sudo windows → kill (`tmux kill-window -t <name>`)
- Tmux windows exist ONLY for sudo password entry, never as task background
- Background long tasks → shell tool `background: true`, not tmux

### B3. Repo-local artifacts

```bash
ls mutants/ 2>/dev/null                 # mutation artifacts (must be gitignored)
git status --ignored --short | head     # untracked junk
git worktree list                       # opencode worktree_create leftovers
```

- mutants/ not gitignored → fix .gitignore
- Worktrees with no unmerged work (`git diff main...branch` empty) → remove
- A report directory of an older recipe (`.clone-audit/` when the recipe writes
  `.clone-reports/`) is ignored output of a finished run → delete

---

# Layer C — System residue (root-owned / foreign-uid)

Root-owned and foreign-uid junk gets deleted too — never skipped, but it needs the
operator's password. On /tmp the sticky bit blocks deleting files you don't own,
so container-mapped UIDs (e.g. 995:980 from Docker builds) land here alongside root's.

### C1. Junk in /tmp owned by root or a foreign uid

Collected during the B1 sweep (e.g. `uv-*.lock` left by container-uid builds, root-owned
stale service logs). Typical pattern: zero-size or abandoned files owned by root/uid-995
while everything around is user-owned.

```bash
# Collect during B1: root-owned…
find /tmp -maxdepth 1 -user root ! -name 'systemd-private-*' \
     ! -path '/tmp/.X11-unix' ! -path '/tmp/.ICE-unix' \
     ! -path '/tmp/.font-unix' ! -path '/tmp/.XIM-unix' -printf '%p\n'
# …and foreign-uid (not root, not your uid), e.g. container leftovers
find /tmp -maxdepth 1 ! -user root ! -user "$(id -u)" \
     ! -name 'systemd-private-*' -printf '%p\n'
```

Exclude always: `systemd-private-*`, X11/ICE/font/XIM sockets, dirs of RUNNING daemons
(verify `pgrep -af <name>` — e.g. a live root codex daemon keeps `/tmp/codex-daemon-0`),
and anything with open handles (`lsof` — an active service's current log stays).

### Sudo protocol (the host's; this one works on a headless server)

1. Verify the exact command first: `sudo -n <cmd>` — if it succeeds passwordless,
   just run it
2. Password needed → assemble ALL root deletions into one command chain
   (`&&`-joined, `\`-wrapped lines for readability)
3. Open a window in the CURRENT tmux session and run the chain there —
   `tmux new-window -n sudo-clean '<chain>; exec bash'` — the operator types the
   password directly in that terminal. Never ask for the password in chat
4. After completion: verify deletion (`ls` the paths), kill the window,
   report freed space

The subagent does NOT run the sudo pass — it only collects and reports the root-list;
the main agent opens the window.

---

## Report format

| Layer | Check | Status | Notes |
|---|---|---|---|
| A1 | Git & sync (branch audit/worktrees/upstream) | ✅/⚠️/❌ | detail, unexplained branches count |
| A2 | GitHub sweep (PRs/CI/alerts/security) | ✅/⚠️/❌ | detail |
| A3 | Quality gates (check/CRAP/mutation) | ✅/⚠️/❌ | detail |
| A4 | Design audits (FSM/stratified/MCP) | ✅/⚠️/❌ | detail |
| A5 | Delivery (release/deploy) | ✅/⚠️/❌ | detail |
| A6 | Meta (docs/template sync) | ✅/⚠️/❌ | detail |
| B | /tmp garbage (RAM freed) | ✅/⚠️/❌ | detail, MB freed |
| B | tmux windows | ✅/⚠️/❌ | detail |
| B | Repo artifacts (mutants/worktrees) | ✅/⚠️/❌ | detail |
| C | Root-owned junk (deleted via sudo) | ✅/⚠️/❌/— | detail |

End with: **actions taken** (one line each, grouped by layer) + **open questions**
(only what needs the operator).
