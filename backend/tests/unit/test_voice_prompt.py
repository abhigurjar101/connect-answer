"""The voice assistant prompt keeps its safety rules and shares the website knowledge."""

from connect.ai.prompts.concierge import concierge_knowledge
from connect.ai.prompts.voice_concierge import voice_concierge_system_prompt


def test_prompt_carries_the_safety_rules() -> None:
    prompt = voice_concierge_system_prompt()
    for expected in (
        "Never imply you're a person",
        "Never ask for patient information",
        "call 911",
        "can't promise a callback",
        "wrong number",
        "sales at connect answer dot com",
        "8 8 8, 9 2 8, 1 3 6 3",
    ):
        assert expected in prompt


def test_prompt_uses_the_same_knowledge_as_the_website_chat() -> None:
    assert concierge_knowledge() in voice_concierge_system_prompt()
