# Repository Hygiene

An agent skill for auditing any repository in three layers — and closing what it
finds on the spot, not surveying it:

- **Project and QA tooling**: git and sync, the GitHub control-plane, quality gates,
  design audits, delivery, and the project's meta (documentation, template sync).
- **Agent traces**: what agents leave on a machine — `/tmp` scratch, finished tmux
  windows, worktrees, mutants.
- **System residue**: root-owned junk that needs the operator's privileges.

Every finding has a standing action: a green bot pull request is merged, a bot run
waiting for approval is approved, trace garbage is deleted, a drifted container is
rebuilt, a secret asks the operator at once. The skill asks only for what is
destructive, irreversible, or a decision.

## How it works

1. **Checks in parallel** — one read-only agent per layer group, each with its
   checklist and a return contract.
2. **One consolidated report** — a table by layer, then the actions taken.
3. **Remediation serialized** — one executor for everything that touches the remote;
   the host's sudo protocol for root-owned residue.

The recipe names it runs come from the Python service template beside the project
(`python-docker-service-template`), the source of truth when repositories move to
one Justfile.

## Install

Clone into the agent skills directory:

```sh
mkdir -p ~/.agents/skills
git clone https://github.com/j2h4u/skill-repo-hygiene.git ~/.agents/skills/repo-hygiene
```

If the destination already exists, inspect it first. Reload skills the way your
agent host asks.

## Use

Ask the agent to check the hygiene of a repository, or invoke the skill by name:

```text
@repo-hygiene
```

Routes: the whole audit by default; `github sweep` for the control-plane alone;
`clean tmp` for the traces; `sync with the template` for the meta layer.

## The sweep script

`scripts/github-sweep` is the deterministic probe of the GitHub layer: one read-only
pass over pull requests, Actions runs, security alerts and settings, branches,
releases and local divergence, printed as `INFO:` lines and `EXCEPTION:` lines
that each carry an `action=`. Two things are the host's to declare: the owners on
the GitHub Free plan (`--free-plan-owner`, or `GITHUB_SWEEP_FREE_PLAN_OWNERS`) and
the repositories to leave alone (`--ignore-file`, or `GITHUB_SWEEP_IGNORE_FILE`).

```sh
python3 scripts/github-sweep owner/repo
python3 -m pytest tests
```

## License

[PolyForm Noncommercial 1.0.0](LICENSE.md) permits use under its stated terms.
For commercial use, request written permission from the copyright holder.
