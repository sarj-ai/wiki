from __future__ import annotations

from collections.abc import Mapping, Sequence

from pydantic import ValidationError
import pytest

from app.pages.schemas import MAX_NAMED_GROUPS, MAX_NAMED_PEOPLE, NamedAudience


@pytest.mark.parametrize(
    "addresses",
    [
        {"people": ["outsider@example.com"]},
        {"groups": ["outsiders@example.com"]},
        {"people": ["not-an-address"]},
        {"people": ["someone@sarj.ai.example.com"]},
        {"people": ["a@b@sarj.ai"]},
        {"people": ["same@sarj.ai", "Same@sarj.ai"]},
        {"people": [f"p{number}@sarj.ai" for number in range(MAX_NAMED_PEOPLE + 1)]},
        {"groups": [f"g{number}@sarj.ai" for number in range(MAX_NAMED_GROUPS + 1)]},
    ],
    ids=[
        "outside-person",
        "outside-group",
        "malformed",
        "lookalike",
        "two-ats",
        "duplicate",
        "too-many-people",
        "too-many-groups",
    ],
)
def test_named_audience_accepts_only_a_few_organization_addresses(
    addresses: Mapping[str, Sequence[str]],
) -> None:
    with pytest.raises(ValidationError):
        NamedAudience.model_validate({"kind": "named", **addresses})


def test_named_audience_normalizes_addresses() -> None:
    audience = NamedAudience.model_validate({"kind": "named", "people": [" Reader@Sarj.ai "]})
    assert audience.people == ("reader@sarj.ai",)
    assert audience.allow_comments
