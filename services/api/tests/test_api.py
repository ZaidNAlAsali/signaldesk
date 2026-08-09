from signaldesk.ai.base import ProviderError


def create_case(client):
    response = client.post(
        "/api/cases",
        json={
            "title": "Portal outage after release",
            "description": "The customer portal is down and the issue is urgent.",
            "requester": "Operations",
            "language": "en",
        },
    )
    assert response.status_code == 201
    return response.json()


def test_full_human_in_the_loop_workflow(client):
    case = create_case(client)
    analysis_response = client.post(f"/api/cases/{case['id']}/analyze")
    assert analysis_response.status_code == 200
    analysis = analysis_response.json()
    assert analysis["priority"] == "high"
    assert client.post(f"/api/cases/{case['id']}/analyze").status_code == 409

    decision_response = client.post(
        f"/api/cases/{case['id']}/decision",
        json={"action": "approve", "actor": "Demo reviewer", "note": "Validated incident impact."},
    )
    assert decision_response.status_code == 200
    duplicate_decision = client.post(
        f"/api/cases/{case['id']}/decision",
        json={"action": "reject", "actor": "Demo reviewer", "note": "Conflicting decision."},
    )
    assert duplicate_decision.status_code == 409

    updated = client.get(f"/api/cases/{case['id']}").json()
    assert updated["status"] == "approved"

    audit = client.get(f"/api/cases/{case['id']}/audit").json()
    assert [item["event_type"] for item in audit] == [
        "case.approved",
        "case.analyzed",
        "case.created",
    ]


def test_override_requires_change(client):
    case = create_case(client)
    analysis = client.post(f"/api/cases/{case['id']}/analyze").json()
    response = client.post(
        f"/api/cases/{case['id']}/decision",
        json={
            "action": "override",
            "actor": "Reviewer",
            "note": "No actual field changed.",
            "category": analysis["category"],
            "priority": analysis["priority"],
        },
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Override must change category or priority"


def test_create_analyze_and_immediate_meaningful_override(client):
    case = create_case(client)
    analysis = client.post(f"/api/cases/{case['id']}/analyze").json()
    assert analysis["category"] == "incident"
    assert analysis["priority"] == "high"

    response = client.post(
        f"/api/cases/{case['id']}/decision",
        json={
            "action": "override",
            "actor": "Reviewer",
            "note": "Confirmed complete public impact.",
            "category": analysis["category"],
            "priority": "critical",
        },
    )

    assert response.status_code == 200
    updated = client.get(f"/api/cases/{case['id']}").json()
    assert updated["status"] == "overridden"
    assert updated["category"] == "incident"
    assert updated["priority"] == "critical"


def test_all_decisions_require_a_meaningful_note(client):
    for action, note in (("approve", ""), ("reject", "   "), ("override", "short")):
        case = create_case(client)
        client.post(f"/api/cases/{case['id']}/analyze")
        payload = {"action": action, "actor": "Reviewer", "note": note}
        if action == "override":
            payload["priority"] = "critical"
        response = client.post(f"/api/cases/{case['id']}/decision", json=payload)
        assert response.status_code == 422


def test_analyze_route_closes_provider_after_success_and_failure(client, monkeypatch):
    closed: list[str] = []

    class TrackingAnalyzer:
        def __init__(self, fail: bool = False):
            self.fail = fail

        def analyze(self, case, session):
            if self.fail:
                raise ProviderError("Synthetic safe provider failure")
            from signaldesk.ai.demo import DemoAnalyzer

            return DemoAnalyzer().analyze(case, session)

        def close(self):
            closed.append("closed")

    first = create_case(client)
    monkeypatch.setattr("signaldesk.main.get_analyzer", lambda _: TrackingAnalyzer())
    assert client.post(f"/api/cases/{first['id']}/analyze").status_code == 200
    assert closed == ["closed"]

    second = create_case(client)
    monkeypatch.setattr("signaldesk.main.get_analyzer", lambda _: TrackingAnalyzer(fail=True))
    response = client.post(f"/api/cases/{second['id']}/analyze")
    assert response.status_code == 503
    assert closed == ["closed", "closed"]
