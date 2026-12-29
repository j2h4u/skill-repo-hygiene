import json
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "github-sweep"
LOADER = SourceFileLoader("github_sweep", str(MODULE_PATH))
SPEC = spec_from_loader(LOADER.name, LOADER)
assert SPEC and SPEC.loader
github_sweep = module_from_spec(SPEC)
sys.modules[SPEC.name] = github_sweep
SPEC.loader.exec_module(github_sweep)


@pytest.mark.parametrize("source", ["explicit", "environment", "remote", "selector"])
def test_ignored_repo_is_skipped_before_repo_probes(tmp_path, monkeypatch, source):
    (tmp_path / "github-audit-ignore.txt").write_text("j2h4u/ignored\n")
    monkeypatch.setattr(github_sweep, "__file__", str(tmp_path / "github-sweep"))
    monkeypatch.delenv("GH_REPO", raising=False)
    if source == "environment":
        monkeypatch.setenv("GH_REPO", "J2H4U/Ignored")
    commands = []

    def runner(command):
        commands.append(command)
        if command[0] == "git":
            remote = "git@github.com:J2H4U/Ignored.git" if source == "remote" else ""
            return subprocess.CompletedProcess(command, 0, remote, "")
        assert source == "selector" and command[:3] == ["gh", "repo", "view"]
        return subprocess.CompletedProcess(command, 0, '{"nameWithOwner":"J2H4U/Ignored"}', "")

    payload = github_sweep.sweep("J2H4U/Ignored" if source == "explicit" else None, runner=runner)
    assert github_sweep.render(payload) == "SWEEP: skipped\nREPO: J2H4U/Ignored"
    assert not commands if source in ("explicit", "environment") else commands


def test_sweep_fetches_only_unique_current_heads_with_pagination():
    actions_commands = []

    def runner(command):
        path = command[2]
        if "--include" in command:
            return subprocess.CompletedProcess(command, 0, "HTTP/2 204\n", "")
        data = []
        if path == "repos/owner/repo":
            data = {"default_branch": "main"}
        elif path == "repos/owner/repo/commits/main":
            data = {"sha": "main-head"}
        elif path == "repos/owner/repo/pulls?state=open&per_page=100":
            data = [{"number": i, "head": {"sha": head}} for i, head in enumerate(
                ("pr-head", "pr-head", "main-head"), start=1
            )]
        elif "/actions/runs?" in path:
            actions_commands.append(command)
            assert "--paginate" in command and "--slurp" in command
            assert "head_sha=" in path
            head = path.split("head_sha=", 1)[1].split("&", 1)[0]
            data = [
                {"total_count": 2, "workflow_runs": [_run(head, run_id=1)]},
                {"total_count": 2, "workflow_runs": [_run(head, run_id=2)]},
            ]
            return subprocess.CompletedProcess(command, 0, json.dumps(data), "")
        if "--slurp" in command:
            data = [data]
        return subprocess.CompletedProcess(command, 0, json.dumps(data), "")

    payload = github_sweep.sweep("owner/repo", runner=runner)

    assert [command[2] for command in actions_commands] == [
        "repos/owner/repo/actions/runs?head_sha=main-head&per_page=100",
        "repos/owner/repo/actions/runs?head_sha=pr-head&per_page=100",
    ]
    assert payload["sections"]["workflow_runs"]["available"]
    assert len(github_sweep._items(payload["sections"]["workflow_runs"])) == 4


@pytest.mark.parametrize("response", [
    subprocess.CompletedProcess([], 1, "", "HTTP 403"),
    subprocess.CompletedProcess([], 0, '[{"total_count":1001,"workflow_runs":[]}]', ""),
    subprocess.CompletedProcess([], 0, '[{}]', ""),
])
def test_scoped_actions_failures_block_instead_of_reporting_clean(response):
    sections = _action_sections([])
    sections["workflow_runs"] = github_sweep._workflow_runs("owner/repo", sections, lambda command: response)

    assert not sections["workflow_runs"]["available"]
    assert any(item.object_name == "workflow_runs" for item in github_sweep._blocked_access(sections))


def _sections(workflow_contents):
    return {
        "codeql_default_setup": {"available": True, "data": {"state": "not_configured"}},
        "workflows": {
            "available": True,
            "data": {"workflows": [{"path": path, "state": "active"} for path in workflow_contents]},
        },
        "workflow_contents": {"available": True, "data": workflow_contents},
    }


@pytest.mark.parametrize("severity", ["critical", "high", "medium", "low"])
def test_code_scanning_reports_rule_severity_and_actual_tool(severity):
    sections = {"code_scanning_alerts": {"available": True, "data": [{
        "rule": {"id": "CVE-1", "security_severity_level": severity},
        "security_severity_level": "high", "tool": {"name": "osv-scanner"}, "html_url": "https://example.test/1",
    }]}}
    finding = github_sweep._alert_exceptions(sections)[0]
    assert (finding.system, finding.severity, finding.action) == ("osv-scanner", severity, "triage_code_scanning_alert")
    assert "CVE-1|https://example.test/1" in finding.render()


def test_code_scanning_preserves_codeql_and_legacy_severity_fallback():
    sections = {"code_scanning_alerts": {"available": True, "data": [
        {"rule": {"id": "a"}, "tool": {"name": "CodeQL"}, "security_severity_level": "medium"},
        {"rule": {"id": "b"}},
    ]}}
    findings = github_sweep._alert_exceptions(sections)
    assert [(x.system, x.severity, x.action) for x in findings] == [
        ("codeql", "medium", "triage_codeql_alert"), ("codeql", "high", "triage_codeql_alert"),
    ]


def test_codeql_default_setup_warning_is_suppressed_by_active_advanced_workflow():
    content = """
    jobs:
      codeql:
        steps:
          - uses: github/codeql-action/init@v3
          - uses: github/codeql-action/analyze@v3
    """
    sections = _sections({".github/workflows/codeql.yml": {"available": True, "data": {"content": content}}})

    assert not any(
        item.action == "configure_codeql_default_setup" for item in github_sweep._config_exceptions(sections)
    )


def test_codeql_default_setup_warning_remains_without_advanced_workflow():
    sections = _sections({})

    findings = github_sweep._config_exceptions(sections)

    assert any(item.action == "configure_codeql_default_setup" for item in findings)


def test_disabled_codeql_workflow_does_not_suppress_warning():
    sections = _sections({".github/workflows/codeql.yml": {"available": True, "data": {"content": ""}}})
    sections["workflows"]["data"]["workflows"][0]["state"] = "disabled_inactivity"
    sections["workflow_contents"]["data"][".github/workflows/codeql.yml"]["data"]["content"] = (
        "- uses: github/codeql-action/init@v3\n- uses: github/codeql-action/analyze@v3\n"
    )

    assert any(item.action == "configure_codeql_default_setup" for item in github_sweep._config_exceptions(sections))


def test_malformed_workflow_contents_retain_default_setup_warning():
    for malformed in (None, {"available": False}, {"available": True, "data": None}, {"available": True, "data": []}):
        sections = _sections({".github/workflows/codeql.yml": malformed})

        findings = github_sweep._config_exceptions(sections)

        assert any(item.action == "configure_codeql_default_setup" for item in findings)


def test_missing_repository_does_not_invent_disabled_dependabot_alerts():
    sections = {
        "repository": {"available": False, "error": "HTTP 404"},
        "vulnerability_alerts_configuration": {
            "available": True,
            "data": {"enabled": False},
        },
    }

    findings = github_sweep._config_exceptions(sections)

    assert not any(item.action == "enable_dependabot_alerts" for item in findings)


def _action_sections(runs, *, tip="default", pr_heads=()):
    return {
        "default_branch_tip": {"available": True, "data": {"sha": tip}},
        "pull_requests": {
            "available": True,
            "data": {"items": [{"head": {"sha": sha}} for sha in pr_heads]},
        },
        "workflow_runs": {"available": True, "data": {"workflow_runs": runs}},
    }


def _run(sha="default", *, status="completed", conclusion="success", run_id=1, **extra):
    return {
        "id": run_id,
        "html_url": f"https://example.test/runs/{run_id}",
        "workflow_id": 7,
        "event": "push",
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "created_at": "2026-07-20T00:00:00Z",
        "updated_at": "2026-07-20T00:00:00Z",
        **extra,
    }


@pytest.mark.parametrize(
    ("status", "conclusion", "severity", "action"),
    [
        ("completed", "failure", "high", "repair_actions_failure"),
        ("completed", "timed_out", "high", "repair_actions_failure"),
        ("completed", "startup_failure", "high", "repair_actions_failure"),
        ("completed", "action_required", "high", "approve_or_repair_actions"),
        ("completed", "cancelled", "warning", "inspect_actions_run"),
        ("completed", "stale", "warning", "inspect_actions_run"),
        ("completed", "success", None, None),
        ("completed", "neutral", None, None),
        ("completed", "skipped", None, None),
    ],
)
def test_current_run_outcome_matrix(status, conclusion, severity, action):
    findings = github_sweep._action_exceptions(_action_sections([_run(status=status, conclusion=conclusion)]), github_sweep.datetime.now(github_sweep.UTC))
    if severity is None:
        assert findings == []
    else:
        assert [(item.severity, item.action) for item in findings] == [(severity, action)]


@pytest.mark.parametrize("status", ["queued", "requested", "waiting", "pending", "in_progress"])
def test_fresh_active_run_is_informational(status):
    now = github_sweep.datetime(2026, 7, 20, 0, 30, tzinfo=github_sweep.UTC)

    assert github_sweep._action_exceptions(
        _action_sections([_run(status=status, conclusion=None)]), now
    ) == []


@pytest.mark.parametrize("status", ["queued", "requested", "waiting", "pending", "in_progress"])
def test_stale_active_run_requires_inspection(status):
    now = github_sweep.datetime(2026, 7, 20, 1, 0, tzinfo=github_sweep.UTC)

    findings = github_sweep._action_exceptions(
        _action_sections([_run(status=status, conclusion=None)]), now
    )

    assert [(item.severity, item.action) for item in findings] == [("warning", "inspect_actions_run")]


def test_fresh_active_main_run_is_rendered_as_running():
    payload = {
        "sections": _action_sections([_run(status="in_progress", conclusion=None)]),
    }

    records = github_sweep._info_records(payload)

    assert any(record.object_name == "latest_main" and record.state == "running" for record in records)


def test_only_default_tip_and_open_pr_heads_are_current():
    runs = [_run("obsolete", conclusion="failure", run_id=1), _run("pr-head", conclusion="failure", run_id=2)]
    findings = github_sweep._action_exceptions(_action_sections(runs, pr_heads=("pr-head",)), github_sweep.datetime.now(github_sweep.UTC))
    assert [item.object_name.split("|")[0] for item in findings] == ["2"]


def test_missing_sha_success_is_ignored_but_problematic_missing_sha_blocks():
    runs = [_run(None, conclusion="success", run_id=1), _run(None, status="queued", conclusion=None, run_id=2)]
    findings = github_sweep._action_exceptions(_action_sections(runs), github_sweep.datetime.now(github_sweep.UTC))
    assert [(item.severity, item.action) for item in findings] == [("blocked", "classify_actions_run")]


def test_missing_sha_unknown_status_blocks_even_with_success_conclusion():
    findings = github_sweep._action_exceptions(
        _action_sections([_run(None, status="mystery", conclusion="success")]), github_sweep.datetime.now(github_sweep.UTC)
    )
    assert findings[0].severity == "blocked"


def test_supersession_requires_exact_identity_sha_event_and_later_time():
    failure = _run("default", conclusion="failure", run_id=1, updated_at="2026-07-20T00:00:00Z")
    success = _run("default", conclusion="success", run_id=2, updated_at="2026-07-21T00:00:00Z")
    assert github_sweep._action_exceptions(_action_sections([failure, success]), github_sweep.datetime.now(github_sweep.UTC)) == []
    success["event"] = "pull_request"
    findings = github_sweep._action_exceptions(_action_sections([failure, success]), github_sweep.datetime.now(github_sweep.UTC))
    assert findings[0].severity == "high"


@pytest.mark.parametrize("conclusion", ["timed_out", "startup_failure", "action_required", "cancelled", "stale"])
def test_later_exact_success_supersedes_every_terminal_problem(conclusion):
    problematic = _run("default", conclusion=conclusion, run_id=1, updated_at="2026-07-20T00:00:00Z")
    success = _run("default", conclusion="success", run_id=2, updated_at="2026-07-21T00:00:00Z")
    assert github_sweep._action_exceptions(
        _action_sections([problematic, success]), github_sweep.datetime.now(github_sweep.UTC)
    ) == []


def test_unavailable_or_malformed_default_tip_blocks():
    for tip in ({"available": False, "error": "403"}, {"available": True, "data": {"sha": 123}}):
        sections = _action_sections([])
        sections["default_branch_tip"] = tip
        findings = github_sweep._action_exceptions(sections, github_sweep.datetime.now(github_sweep.UTC))
        assert findings[0].severity == "blocked"


def test_findings_sort_blocked_then_high_then_warning_before_truncation():
    payload = {"repo": "x", "sections": {"default_branch_tip": {"available": True, "data": {"sha": "default"}}, "pull_requests": {"available": True, "data": {"items": []}}, "workflow_runs": {"available": True, "data": {"workflow_runs": [_run(conclusion="failure"), _run(status="queued", conclusion=None, run_id=2), _run(conclusion="wat", run_id=3)]}}}}
    findings = github_sweep._exceptions(payload, github_sweep.datetime.now(github_sweep.UTC))
    assert [item.severity for item in findings[:3]] == ["blocked", "high", "warning"]


def test_security_severity_sorting_and_summary_counts():
    alerts = [{"rule": {"id": severity, "security_severity_level": severity}} for severity in ("low", "high", "medium", "critical")]
    payload = {"repo": "x", "sections": {"code_scanning_alerts": {"available": True, "data": alerts}}}
    findings = github_sweep._exceptions(payload, github_sweep.datetime.now(github_sweep.UTC))
    security = [item for item in findings if item.system == "codeql"]
    assert [item.severity for item in security] == ["critical", "high", "medium", "low"]
    summary = github_sweep._summary(security)
    assert "total=4 blocked=0 high=1 warning=0" in summary
    assert "critical=1 medium=1 low=1" in summary


def test_render_status_uses_all_findings(monkeypatch):
    records = [github_sweep.ExceptionRecord("x", str(i), "warning", "inspect", "noise") for i in range(10)]
    records.append(github_sweep.ExceptionRecord("x", "late", "blocked", "repair", "must_not_hide"))
    monkeypatch.setattr(github_sweep, "_exceptions", lambda payload, now: records)
    output = github_sweep.render({"repo": "x", "sections": {}}, now=github_sweep.datetime.now(github_sweep.UTC))
    assert output.splitlines()[0] == "SWEEP: blocked"
    assert "SUMMARY: total=11 blocked=1" in output
    assert "must_not_hide" in output


def test_pull_request_info_reports_complete_inventory():
    payload = {
        "sections": {
            "pull_requests": {
                "available": True,
                "data": {
                    "items": [],
                    "coverage": {"source": "github_api", "complete": True, "partial_reasons": []},
                },
            }
        }
    }

    records = github_sweep._info_records(payload)

    assert any(
        record.system == "pull_requests"
        and record.object_name == "open"
        and record.detail == "fetched_via=github_api;count=0;complete=true"
        for record in records
    )


def test_partial_pull_request_inventory_blocks_sweep():
    payload = {
        "repo": "owner/repo",
        "sections": {
            "pull_requests": {
                "available": True,
                "data": {
                    "items": [],
                    "coverage": {
                        "source": "github_api",
                        "complete": False,
                        "partial_reasons": ["pull request #1 checks: HTTP 403"],
                    },
                },
            }
        },
    }

    output = github_sweep.render(payload, now=github_sweep.datetime.now(github_sweep.UTC))

    assert output.splitlines()[0] == "SWEEP: blocked"
    assert "EXCEPTION: pull_requests open_inventory blocked" in output
    assert "complete=false" in output


def test_pull_request_exception_includes_review_sufficient_fields():
    sections = {
        "pull_requests": {
            "available": True,
            "data": {
                "items": [
                    {
                        "number": 7,
                        "html_url": "https://example.test/pull/7",
                        "title": "chore(deps): bump protobuf",
                        "user": {"login": "dependabot[bot]", "type": "Bot"},
                        "base": {"ref": "main"},
                        "head": {"ref": "dependabot/protobuf", "sha": "abc123def456"},
                        "draft": False,
                        "mergeable": True,
                        "mergeable_state": "clean",
                        "changed_files": 1,
                        "additions": 9,
                        "deletions": 9,
                        "updated_at": "2026-09-21T02:13:11Z",
                        "review_state": "review_required",
                        "check_state": "in_progress",
                        "checks": {
                            "available": True,
                            "data": {
                                "check_runs": [
                                    {"name": "unit", "status": "completed", "conclusion": "success"},
                                    {"name": "lint", "status": "in_progress", "conclusion": None},
                                ]
                            },
                        },
                    }
                ],
                "coverage": {"source": "github_api", "complete": True, "partial_reasons": []},
            },
        },
        "workflow_runs": {"available": True, "data": {"workflow_runs": []}},
    }

    findings = github_sweep._pr_exceptions(sections)
    reason = findings[0].reason

    assert "base=main" in reason
    assert "branch=dependabot/protobuf" in reason
    assert "head_sha=abc123def456" in reason
    assert "draft=false" in reason
    assert "mergeable=true" in reason
    assert "check_count=2" in reason
    assert "pending_checks=lint" in reason
    assert "updated_at=2026-09-21T02:13:11Z" in reason


def _branch_sections(*branches):
    return {"branches": {"available": True, "data": {"branches": list(branches)}}}


def test_merged_branch_without_pr_requires_deletion():
    sections = _branch_sections(
        {"name": "old", "ahead_by": 0, "age_days": 12, "last_subject": "x", "open_pr": None}
    )

    exceptions = github_sweep._branch_exceptions(sections)

    assert len(exceptions) == 1
    assert exceptions[0].action == "delete_merged_branch"
    assert "merged_leftover" in exceptions[0].reason


def test_abandoned_branch_without_pr_requires_review():
    sections = _branch_sections(
        {"name": "wip", "ahead_by": 3, "age_days": 5, "last_subject": "wip: thing", "open_pr": None}
    )

    exceptions = github_sweep._branch_exceptions(sections)

    assert len(exceptions) == 1
    assert exceptions[0].action == "review_abandoned_branch"
    assert "ahead=3" in exceptions[0].reason
    assert "last=wip:_thing" in exceptions[0].reason


def test_branch_with_open_pr_is_not_an_exception():
    sections = _branch_sections(
        {"name": "feat", "ahead_by": 2, "age_days": 1, "last_subject": "s", "open_pr": 9}
    )

    assert github_sweep._branch_exceptions(sections) == []


def test_unknown_merge_state_without_pr_is_surfaced():
    sections = _branch_sections(
        {"name": "weird", "ahead_by": None, "age_days": None, "last_subject": "unknown", "open_pr": None}
    )

    exceptions = github_sweep._branch_exceptions(sections)

    assert len(exceptions) == 1
    assert exceptions[0].action == "review_abandoned_branch"
    assert "ahead=unknown" in exceptions[0].reason


def test_branch_inventory_info_counts_tracked_and_leftovers():
    payload = {
        "sections": _branch_sections(
            {"name": "a", "open_pr": 4, "ahead_by": 2},
            {"name": "b", "open_pr": None, "ahead_by": 0},
        )
    }

    records = github_sweep._info_records(payload)

    inventory = [record for record in records if record.object_name == "inventory"]
    assert inventory and inventory[0].detail == "total=2;tracked=1;merged_leftovers=1"
    tracked = [record for record in records if record.object_name == "a"]
    assert tracked and tracked[0].state == "tracked" and "pr#4" in tracked[0].detail


def test_plan_gating_hides_unavailable_scanners():
    sections = {
        "code_scanning_alerts": {"available": False, "error": "403"},
        "secret_scanning_alerts": {"available": False, "error": "404"},
        "dependabot_alerts": {"available": False, "error": "403"},
    }

    gated = github_sweep._blocked_access(sections, plan_gated=True)
    plain = github_sweep._blocked_access(sections, plan_gated=False)

    assert [exception.object_name for exception in gated] == ["dependabot_alerts"]
    assert len(plain) == 3


def test_plan_gating_suppresses_secret_scanning_suggestions():
    sections = {
        "repository": {"available": True, "data": {}},
        "security_and_analysis": {
            "available": True,
            "data": {
                "secret_scanning": {"status": "disabled"},
                "secret_scanning_push_protection": {"status": "disabled"},
            },
        },
    }

    gated = github_sweep._config_exceptions(sections, plan_gated=True, repo_private=True)
    plain = github_sweep._config_exceptions(sections, plan_gated=False, repo_private=False)

    assert gated == []
    assert len(plain) == 2


def test_private_vulnerability_reporting_never_suggested_on_private_repos():
    sections = {
        "repository": {"available": True, "data": {}},
        "private_vulnerability_reporting": {"available": True, "data": {"enabled": False}},
    }

    assert github_sweep._config_exceptions(sections, repo_private=True) == []
    assert len(github_sweep._config_exceptions(sections, repo_private=False)) == 1


def test_local_only_branch_with_unmerged_commits_is_reported():
    def runner(command):
        if command == ["git", "rev-parse", "--verify", "-q", "main"]:
            return subprocess.CompletedProcess(command, 0, "sha\n", "")
        if command[1] == "for-each-ref":
            return subprocess.CompletedProcess(command, 0, "main\nfeat/x\n", "")
        if command == ["git", "rev-parse", "-q", "--verify", "origin/feat/x"]:
            return subprocess.CompletedProcess(command, 1, "", "")
        if command == ["git", "rev-list", "--count", "main..feat/x"]:
            return subprocess.CompletedProcess(command, 0, "2\n", "")
        return subprocess.CompletedProcess(command, 1, "", "")

    exceptions = github_sweep._local_branch_exceptions(runner)

    assert len(exceptions) == 1
    assert exceptions[0].object_name == "local/feat/x"
    assert exceptions[0].action == "review_abandoned_branch"
    assert "local_only;ahead=2" == exceptions[0].reason


def _private_repo_runner(commands):
    """Answers one probe — the repository, private, of j2h4u — and nothing else."""

    def runner(command):
        commands.append(command)
        if command[:3] == ["gh", "api", "repos/j2h4u/demo"]:
            data = {"name": "demo", "private": True, "owner": {"login": "j2h4u"}, "default_branch": "main"}
            return subprocess.CompletedProcess(command, 0, json.dumps(data), "")
        return subprocess.CompletedProcess(command, 1, "", "unavailable")

    return runner


def test_free_plan_owners_are_declared_by_the_environment(monkeypatch):
    monkeypatch.setenv("GITHUB_SWEEP_FREE_PLAN_OWNERS", " J2H4U , someone, ,Other ")
    assert github_sweep._free_plan_owners() == frozenset({"j2h4u", "someone", "other"})
    monkeypatch.delenv("GITHUB_SWEEP_FREE_PLAN_OWNERS")
    assert github_sweep._free_plan_owners() == frozenset()


def test_the_ignore_file_takes_comments_and_may_be_absent(tmp_path):
    path = tmp_path / "ignore.txt"
    assert github_sweep._ignored_repositories(path) == set()
    path.write_text("# retired\nJ2H4U/Old  # a note\n\nj2h4u/quizbot\n")
    assert github_sweep._ignored_repositories(path) == {"j2h4u/old", "j2h4u/quizbot"}


def test_a_declared_free_plan_owner_gates_the_plan_sections(monkeypatch):
    monkeypatch.delenv("GITHUB_SWEEP_FREE_PLAN_OWNERS", raising=False)
    absent = Path("/nonexistent/github-audit-ignore.txt")
    gated = github_sweep.sweep(
        "j2h4u/demo", runner=_private_repo_runner([]), ignore_file=absent, free_plan_owners=frozenset({"J2H4U"})
    )
    plain = github_sweep.sweep(
        "j2h4u/demo", runner=_private_repo_runner([]), ignore_file=absent, free_plan_owners=frozenset()
    )
    assert (gated["plan_gated"], plain["plan_gated"]) == (True, False)


def test_the_environment_declares_the_owner_too(monkeypatch):
    monkeypatch.setenv("GITHUB_SWEEP_FREE_PLAN_OWNERS", "j2h4u")
    payload = github_sweep.sweep(
        "j2h4u/demo", runner=_private_repo_runner([]), ignore_file=Path("/nonexistent/github-audit-ignore.txt")
    )
    assert payload["plan_gated"] is True


def test_a_missing_ignore_file_ignores_nothing(tmp_path):
    commands = []
    payload = github_sweep.sweep("j2h4u/demo", runner=_private_repo_runner(commands), ignore_file=tmp_path / "absent.txt")
    assert payload["repo"] == "j2h4u/demo"
    assert commands


def test_the_command_line_takes_the_owner_and_the_ignore_file(tmp_path, monkeypatch):
    seen = {}

    def sweep(repo, **options):
        seen.update(repo=repo, **options)
        return {"repo": repo, "skipped": True}

    monkeypatch.setattr(github_sweep, "sweep", sweep)
    path = tmp_path / "ignore.txt"
    code = github_sweep.main(
        ["--free-plan-owner", "J2H4U", "--free-plan-owner", "other", "--ignore-file", str(path), "j2h4u/demo"]
    )
    assert code == 0
    assert seen == {"repo": "j2h4u/demo", "free_plan_owners": frozenset({"j2h4u", "other"}), "ignore_file": path}


@pytest.mark.parametrize(
    "remote, repo, expected",
    [
        ("git@github.com:J2H4U/Demo.git\n", "j2h4u/demo", True),
        ("https://github.com/j2h4u/demo\n", "j2h4u/demo", True),
        ("git@github.com:j2h4u/other.git\n", "j2h4u/demo", False),
        ("", "j2h4u/demo", False),
        ("git@github.com:j2h4u/other.git\n", None, True),
    ],
)
def test_the_cwd_is_the_repo_only_when_its_origin_names_it(monkeypatch, remote, repo, expected):
    # The local state of the working directory belongs to the sweep of its own
    # repository; from another checkout it is another's, and is left out
    monkeypatch.setattr(
        github_sweep,
        "_subprocess_runner",
        lambda command: subprocess.CompletedProcess(command, 0 if remote else 1, remote, ""),
    )
    assert github_sweep._cwd_is_the_repo(repo) is expected


def test_the_local_state_of_another_checkout_is_not_swept(monkeypatch):
    sentinel = github_sweep.ExceptionRecord("git", "dirty", "warning", "inspect_dirty_worktree", "x")
    monkeypatch.setattr(github_sweep, "_local_git_exceptions", lambda: [sentinel])
    monkeypatch.setattr(github_sweep, "_cwd_is_the_repo", lambda repo: False)
    findings = github_sweep._exceptions({"repo": "j2h4u/demo", "sections": {}}, github_sweep.datetime.now(github_sweep.UTC))
    assert sentinel not in findings


def test_squash_merged_remote_branch_requires_deletion_and_counts_as_leftover():
    sections = _branch_sections(
        {
            "name": "dependabot/uv/gitpython-3.2.1",
            "ahead_by": 1,
            "age_days": 59,
            "last_subject": "bump",
            "open_pr": None,
            "closed_pr": {"number": 12, "merged": True},
        }
    )

    exceptions = github_sweep._branch_exceptions(sections)
    assert len(exceptions) == 1
    assert exceptions[0].action == "delete_merged_branch"
    assert "merged_pr=#12" in exceptions[0].reason

    records = github_sweep._info_records({"sections": sections})
    inventory = [record for record in records if record.object_name == "inventory"]
    assert inventory and inventory[0].detail == "total=1;tracked=0;merged_leftovers=1"


def test_closed_unmerged_remote_branch_includes_pr_context():
    sections = _branch_sections(
        {
            "name": "old/rejected",
            "ahead_by": 2,
            "age_days": 10,
            "last_subject": "rejected_change",
            "open_pr": None,
            "closed_pr": {"number": 13, "merged": False},
        }
    )

    exceptions = github_sweep._branch_exceptions(sections)
    assert len(exceptions) == 1
    assert exceptions[0].action == "review_abandoned_branch"
    assert "closed_pr=#13" in exceptions[0].reason


def test_sweep_skips_dead_endpoints_and_lazy_workflow_contents():
    seen_paths = []

    def runner(command):
        if command[0] == "gh" and len(command) >= 3:
            path = command[2]
            seen_paths.append(path)
            if path == "repos/owner/repo":
                return subprocess.CompletedProcess(command, 0, json.dumps({"default_branch": "main"}), "")
            if path == "repos/owner/repo/code-scanning/default-setup":
                return subprocess.CompletedProcess(command, 0, json.dumps({"state": "configured"}), "")
            if path == "repos/owner/repo/actions/workflows?per_page=100":
                return subprocess.CompletedProcess(
                    command, 0, json.dumps([{"workflows": [{"path": ".github/workflows/ci.yml", "state": "active"}]}]), ""
                )
            if path == "repos/owner/repo/commits/main":
                return subprocess.CompletedProcess(command, 0, json.dumps({"sha": "main-head"}), "")
        if "--include" in command:
            return subprocess.CompletedProcess(command, 0, "HTTP/2 204\n", "")
        data = [[]] if "--slurp" in command else []
        return subprocess.CompletedProcess(command, 0, json.dumps(data), "")

    github_sweep.sweep("owner/repo", runner=runner)

    assert not any("rulesets" in p for p in seen_paths)
    assert not any("/protection" in p for p in seen_paths)
    assert not any("contents/.github/workflows/" in p for p in seen_paths)


def test_local_git_exceptions_reports_local_branches_without_upstream():
    def runner(command):
        if command == ["git", "rev-parse", "--is-inside-work-tree"]:
            return subprocess.CompletedProcess(command, 0, "true\n", "")
        if command == ["git", "status", "--porcelain=v1"]:
            return subprocess.CompletedProcess(command, 0, "", "")
        if command == ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"]:
            return subprocess.CompletedProcess(command, 128, "", "fatal: no upstream")
        if command == ["git", "rev-parse", "--verify", "-q", "trunk"]:
            return subprocess.CompletedProcess(command, 0, "sha\n", "")
        if command[1] == "for-each-ref":
            return subprocess.CompletedProcess(command, 0, "trunk\nmerged-local\nwip-local\n", "")
        if command[:3] == ["git", "rev-parse", "-q"] and command[3] == "--verify":
            return subprocess.CompletedProcess(command, 1, "", "")
        if command == ["git", "rev-list", "--count", "trunk..merged-local"]:
            return subprocess.CompletedProcess(command, 0, "0\n", "")
        if command == ["git", "rev-list", "--count", "trunk..wip-local"]:
            return subprocess.CompletedProcess(command, 0, "3\n", "")
        return subprocess.CompletedProcess(command, 1, "", "")

    findings = github_sweep._local_git_exceptions(runner=runner, default_branch="trunk")
    by_name = {f.object_name: f for f in findings}
    assert by_name["local/merged-local"].action == "delete_merged_branch"
    assert by_name["local/wip-local"].action == "review_abandoned_branch"
    assert by_name["local/wip-local"].reason == "local_only;ahead=3"


def test_cwd_is_the_repo_uses_injected_runner():
    def runner(command):
        assert command == ["git", "remote", "get-url", "origin"]
        return subprocess.CompletedProcess(command, 0, "git@github.com:j2h4u/demo.git\n", "")

    assert github_sweep._cwd_is_the_repo("j2h4u/demo", runner=runner) is True
    assert github_sweep._cwd_is_the_repo("j2h4u/other", runner=runner) is False

