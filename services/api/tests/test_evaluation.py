import json
import sys

import pytest

from scripts.evaluate import evaluate, main


def write_case(path, **overrides):
    row = {
        "id": "gate-case",
        "language": "en",
        "title": "Customer portal outage",
        "description": "The customer portal is down and all users are blocked.",
        "expected_category": "incident",
        "expected_priority": "high",
        "expected_policy": "incident__en__response",
        **overrides,
    }
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")


def test_evaluation_requires_exact_expected_policy(tmp_path):
    dataset = tmp_path / "wrong-policy.jsonl"
    write_case(dataset, expected_policy="service__en__requests")

    result = evaluate(dataset)

    assert result["metrics"]["policy_top1_exact_accuracy"] == 0
    assert result["failures"][0]["expected"]["top_policy"] == "service__en__requests"
    assert result["failures"][0]["actual"]["top_policy"] == "incident__en__response"


def test_evaluation_command_exits_nonzero_when_any_case_fails(tmp_path, monkeypatch, capsys):
    dataset = tmp_path / "failing.jsonl"
    write_case(dataset, expected_priority="low")
    monkeypatch.setattr(sys, "argv", ["evaluate", "--dataset", str(dataset)])

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 1
    assert '"gate_passed": false' in capsys.readouterr().out


def test_evaluation_command_returns_normally_when_gate_passes(tmp_path, monkeypatch, capsys):
    dataset = tmp_path / "passing.jsonl"
    write_case(dataset)
    monkeypatch.setattr(sys, "argv", ["evaluate", "--dataset", str(dataset)])

    main()

    assert '"gate_passed": true' in capsys.readouterr().out
