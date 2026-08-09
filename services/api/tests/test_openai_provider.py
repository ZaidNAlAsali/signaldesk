import json

import httpx
import pytest

from signaldesk.ai.base import ProviderError
from signaldesk.ai.openai import OpenAIAnalyzer
from signaldesk.config import Settings
from signaldesk.models import Case


def provider_response(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": text}],
                }
            ]
        },
    )


def policy_evidence_from_provider_input(request_text: str) -> list[dict]:
    serialized = request_text.split("BEGIN_POLICY_EVIDENCE\n", 1)[1].split("\nEND_POLICY_EVIDENCE", 1)[0]
    return json.loads(serialized)


def test_openai_adapter_redacts_input_and_parses_structured_output(db):
    observed: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["authorization"] = request.headers["authorization"]
        observed["body"] = json.loads(request.content)
        return provider_response(
            json.dumps(
                {
                    "summary": "External vendor transfer requires privacy review.",
                    "category": "compliance",
                    "priority": "high",
                    "risk_score": 74,
                    "confidence": 0.91,
                    "rationale": "Personal data would be sent to an external processor.",
                    "recommended_action": "Pause the transfer and obtain privacy and security approval.",
                }
            )
        )

    settings = Settings(
        ai_provider="openai",
        openai_api_key="test-key",  # pragma: allowlist secret
        openai_model="test-model",
        openai_base_url="https://provider.test/v1",
    )
    analyzer = OpenAIAnalyzer(settings, transport=httpx.MockTransport(handler))
    case = Case(
        reference="OPS-TEST-OPENAI",
        title="Temporary access review",
        description="Grant access permission to owner@example.com for an external audit.",
        requester="Operations",
        language="en",
    )

    result = analyzer.analyze(case, db)

    request_text = observed["body"]["input"]
    assert "owner@example.com" not in request_text
    assert "<EMAIL_1>" in request_text
    assert observed["authorization"] == "Bearer test-key"
    assert observed["body"]["text"]["format"]["type"] == "json_schema"
    assert result.provider == "openai:test-model"
    assert result.category == "compliance"
    assert result.redactions[0].kind == "email"
    sent_evidence = policy_evidence_from_provider_input(request_text)
    assert sent_evidence == [item.model_dump(mode="json") for item in result.policy_evidence]
    assert sent_evidence[0]["source_id"] == "access-test"
    assert sent_evidence[0]["source_language"] == "en"
    assert len(sent_evidence[0]["source_content_sha256"]) == 64


@pytest.mark.parametrize(
    ("case", "provider_category", "expected_source", "expected_language"),
    [
        (
            Case(
                reference="OPS-EVIDENCE-EN",
                title="Public portal outage",
                description="The public customer portal is down and all users are blocked.",
                requester="Operations",
                language="en",
            ),
            "service",
            "incident-test",
            "en",
        ),
        (
            Case(
                reference="OPS-EVIDENCE-AR",
                title="طلب تحديث بيانات العميل",
                description="يرجى تنفيذ طلب الخدمة وتأكيد تحديث بيانات العميل.",
                requester="خدمة العملاء",
                language="ar",
            ),
            "incident",
            "service-test",
            "ar",
        ),
    ],
)
def test_external_policy_evidence_is_exactly_the_bilingual_evidence_sent_to_provider(
    db, case, provider_category, expected_source, expected_language
):
    observed: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["body"] = json.loads(request.content)
        return provider_response(
            json.dumps(
                {
                    "summary": "Provider output is deliberately categorized differently.",
                    "category": provider_category,
                    "priority": "low",
                    "risk_score": 20,
                    "confidence": 0.75,
                    "rationale": "The returned category must not rewrite local input evidence.",
                    "recommended_action": "A reviewer should compare the output with the supplied evidence.",
                }
            )
        )

    analyzer = OpenAIAnalyzer(
        Settings(
            ai_provider="openai",
            openai_api_key="test-key",  # pragma: allowlist secret
            openai_base_url="https://provider.test/v1",
        ),
        transport=httpx.MockTransport(handler),
    )
    result = analyzer.analyze(case, db)

    sent = policy_evidence_from_provider_input(observed["body"]["input"])
    displayed = [item.model_dump(mode="json") for item in result.policy_evidence]
    assert displayed == sent
    assert displayed[0]["source_id"] == expected_source
    assert displayed[0]["source_language"] == expected_language
    assert result.category.value == provider_category


def test_openai_adapter_returns_safe_error_for_invalid_output(db):
    analyzer = OpenAIAnalyzer(
        Settings(
            ai_provider="openai",
            openai_api_key="test-key",  # pragma: allowlist secret
            openai_base_url="https://provider.test/v1",
        ),
        transport=httpx.MockTransport(lambda _: provider_response("not-json")),
    )
    case = Case(
        reference="OPS-TEST-BAD",
        title="Review this request",
        description="Review this sufficiently detailed operational request.",
        requester="Operations",
        language="en",
    )

    with pytest.raises(ProviderError, match="invalid structured response"):
        analyzer.analyze(case, db)


def test_openai_adapter_rejects_provider_authored_policy_evidence(db):
    output = {
        "summary": "Provider attempted to attach its own policy evidence.",
        "category": "service",
        "priority": "low",
        "risk_score": 20,
        "confidence": 0.7,
        "rationale": "Provider evidence is outside the trusted response contract.",
        "recommended_action": "Reject the response and preserve only local evidence.",
        "policy_evidence": [{"source_id": "invented"}],
    }
    analyzer = OpenAIAnalyzer(
        Settings(
            ai_provider="openai",
            openai_api_key="test-key",  # pragma: allowlist secret
            openai_base_url="https://provider.test/v1",
        ),
        transport=httpx.MockTransport(lambda _: provider_response(json.dumps(output))),
    )
    case = Case(
        reference="OPS-TEST-UNTRUSTED",
        title="Review this service request",
        description="Review this sufficiently detailed service request before routing.",
        requester="Operations",
        language="en",
    )

    with pytest.raises(ProviderError, match="invalid structured response"):
        analyzer.analyze(case, db)


def test_openai_compatible_chat_completions_mode(db):
    observed: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["path"] = request.url.path
        observed["body"] = json.loads(request.content)
        content = json.dumps(
            {
                "summary": "Portal outage requires incident coordination.",
                "category": "incident",
                "priority": "high",
                "risk_score": 74,
                "confidence": 0.9,
                "rationale": "External users cannot reach the portal.",
                "recommended_action": "Assign an incident owner and confirm customer impact.",
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    analyzer = OpenAIAnalyzer(
        Settings(
            ai_provider="openai",
            openai_api_key="test-key",  # pragma: allowlist secret
            openai_api_mode="chat_completions",
            openai_base_url="https://provider.test/inference",
            provider_label="github-models",
            openai_model="openai/gpt-4.1-mini",
        ),
        transport=httpx.MockTransport(handler),
    )
    result = analyzer.analyze(
        Case(
            reference="OPS-CHAT-1",
            title="Portal outage",
            description="The public customer portal is down and all users are blocked.",
            requester="Operations",
            language="en",
        ),
        db,
    )

    assert observed["path"].endswith("/chat/completions")
    assert observed["body"]["response_format"]["type"] == "json_schema"
    assert result.provider == "github-models:openai/gpt-4.1-mini"
    assert result.category == "incident"


def test_openai_adapter_retries_transient_status_then_succeeds(db):
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return provider_response(
            json.dumps(
                {
                    "summary": "Portal outage requires coordinated incident response.",
                    "category": "incident",
                    "priority": "high",
                    "risk_score": 74,
                    "confidence": 0.9,
                    "rationale": "External users are blocked from the public portal.",
                    "recommended_action": "Assign an incident owner and confirm customer impact.",
                }
            )
        )

    analyzer = OpenAIAnalyzer(
        Settings(
            ai_provider="openai",
            openai_api_key="test-key",  # pragma: allowlist secret
            openai_base_url="https://provider.test/v1",
            provider_max_retries=1,
            provider_retry_backoff_seconds=0,
        ),
        transport=httpx.MockTransport(handler),
    )
    result = analyzer.analyze(
        Case(
            reference="OPS-RETRY-1",
            title="Portal outage",
            description="The public portal is down and all users are blocked.",
            requester="Operations",
            language="en",
        ),
        db,
    )

    assert result.category.value == "incident"
    assert calls == 2


def test_openai_adapter_bounds_timeout_retries(db):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("provider timed out", request=request)

    analyzer = OpenAIAnalyzer(
        Settings(
            ai_provider="openai",
            openai_api_key="test-key",  # pragma: allowlist secret
            openai_base_url="https://provider.test/v1",
            provider_max_retries=1,
            provider_retry_backoff_seconds=0,
        ),
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ProviderError, match="provider timed out"):
        analyzer.analyze(
            Case(
                reference="OPS-TIMEOUT-1",
                title="Review this request",
                description="Review this sufficiently detailed operational request.",
                requester="Operations",
                language="en",
            ),
            db,
        )
    assert calls == 2


def test_openai_adapter_closes_owned_http_client():
    analyzer = OpenAIAnalyzer(
        Settings(
            ai_provider="openai",
            openai_api_key="test-key",  # pragma: allowlist secret
            openai_base_url="https://provider.test/v1",
        ),
        transport=httpx.MockTransport(lambda _: provider_response("{}")),
    )

    assert analyzer.client.is_closed is False
    analyzer.close()
    assert analyzer.client.is_closed is True


def test_openai_adapter_requires_key():
    with pytest.raises(ProviderError, match="OPENAI_API_KEY"):
        OpenAIAnalyzer(Settings(ai_provider="openai", openai_api_key=None))
