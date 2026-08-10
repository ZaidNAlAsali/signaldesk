import hashlib
import math
import re
from dataclasses import dataclass

from .models import Policy
from .schemas import PolicyEvidence

TOKEN_RE = re.compile(r"[\w؀-ۿ]+", re.UNICODE)
STOP = {"the", "and", "for", "with", "this", "that", "from", "into", "على", "من", "في", "إلى", "و"}


@dataclass(frozen=True)
class RankedPolicy:
    policy: Policy
    score: float


def tokenize(text: str) -> list[str]:
    return [token.lower() for token in TOKEN_RE.findall(text) if len(token) > 2 and token.lower() not in STOP]


def rank_policies(
    query: str,
    policies: list[Policy],
    limit: int = 3,
    category: str | None = None,
    language: str | None = None,
) -> list[PolicyEvidence]:
    query_tokens = tokenize(query)
    if not query_tokens:
        return []
    query_set = set(query_tokens)
    ranked: list[RankedPolicy] = []
    for policy in policies:
        tokens = tokenize(f"{policy.title} {policy.category} {policy.content}")
        if not tokens:
            continue
        counts = {token: tokens.count(token) for token in query_set}
        overlap = sum(math.log1p(count) for count in counts.values() if count)
        category_matches = bool(category and policy.category == category)
        if overlap <= 0 and not category_matches:
            continue
        category_bonus = 3.0 if category_matches else 0.0
        language_bonus = 1.0 if language and policy.language == language else 0.0
        score = overlap + category_bonus + language_bonus
        ranked.append(RankedPolicy(policy, round(score, 3)))
    ranked.sort(key=lambda item: (-item.score, item.policy.slug))
    return [
        PolicyEvidence(
            source_id=item.policy.slug,
            source_title=item.policy.title,
            source_language=item.policy.language,
            source_content_sha256=hashlib.sha256(item.policy.content.encode("utf-8")).hexdigest(),
            excerpt=item.policy.content[:220].strip(),
            retrieval_score=item.score,
        )
        for item in ranked[:limit]
    ]
