"""The Azure Translator and text to speech adapters, and the speech adapter's languages, with
nothing sent anywhere: a fake transport stands in for the service. All words are invented."""

from __future__ import annotations

import contextlib
import json

import httpx
import pytest
from structlog.testing import capture_logs

from connect.integrations.ports import NoAnswer, NotConnected
from connect.integrations.speech.azure.client import AzureSpeechToText
from connect.integrations.translator.azure.client import (
    AzureTranslator,
    batches_of,
    translations_of,
)
from connect.integrations.tts.azure.client import AzureTextToSpeech, ssml_of


def _sink(sent: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200)

    return httpx.MockTransport(handler)


def test_the_translator_without_settings_is_not_set_up_and_sends_nothing() -> None:
    sent: list[httpx.Request] = []
    for endpoint, key in (("", ""), ("https://x.example.test", ""), ("http://insecure", "k")):
        translator = AzureTranslator(endpoint=endpoint, api_key=key, transport=_sink(sent))
        assert not translator.configured
        with pytest.raises(NotConnected, match="not set up"):
            translator.translate(texts=["Take one tablet."], to="es")
    assert sent == []


def test_the_translator_sends_the_key_region_and_texts_and_reads_the_answer() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json=[{"translations": [{"text": f"es:{item['Text']}", "to": "es"}]} for item in body],
        )

    translator = AzureTranslator(
        endpoint="https://api-nam.example.test/",
        api_key="test-key",
        region="eastus",
        transport=httpx.MockTransport(answer),
    )
    assert translator.translate(texts=["Drink water.", "Rest."], to="es", source="en") == [
        "es:Drink water.",
        "es:Rest.",
    ]
    (request,) = seen
    assert request.url.path == "/translate"
    assert request.url.params["api-version"] == "3.0"
    assert request.url.params["to"] == "es" and request.url.params["from"] == "en"
    assert request.headers["Ocp-Apim-Subscription-Key"] == "test-key"
    assert request.headers["Ocp-Apim-Subscription-Region"] == "eastus"
    assert json.loads(request.content) == [{"Text": "Drink water."}, {"Text": "Rest."}]


def test_the_translator_lets_the_service_detect_the_language_when_none_is_given() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"translations": [{"text": "ok", "to": "en"}]}])

    translator = AzureTranslator(
        endpoint="https://api-nam.example.test", api_key="k", transport=httpx.MockTransport(answer)
    )
    translator.translate(texts=["Esta bien."], to="en")
    assert "from" not in seen[0].url.params
    assert "Ocp-Apim-Subscription-Region" not in seen[0].headers


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, NotConnected), (403, NotConnected), (429, NoAnswer), (500, NoAnswer), (503, NoAnswer)],
)
def test_the_translator_turns_refusals_into_plain_errors(
    status: int, error: type[Exception]
) -> None:
    translator = AzureTranslator(
        endpoint="https://api-nam.example.test",
        api_key="k",
        transport=httpx.MockTransport(lambda _r: httpx.Response(status)),
    )
    with pytest.raises(error):
        translator.translate(texts=["Hello."], to="es")


def test_the_translator_refuses_an_answer_that_does_not_match_the_texts() -> None:
    with pytest.raises(NoAnswer):
        translations_of([{"translations": [{"text": "a"}]}], 2)
    with pytest.raises(NoAnswer):
        translations_of([{"translations": []}], 1)
    with pytest.raises(NoAnswer):
        translations_of({"error": "x"}, 1)
    translator = AzureTranslator(
        endpoint="https://api-nam.example.test",
        api_key="k",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="not json")),
    )
    with pytest.raises(NoAnswer):
        translator.translate(texts=["Hello."], to="es")


def test_a_long_list_of_texts_is_sent_in_several_requests_in_order() -> None:
    texts = [f"line {n}" for n in range(250)]
    groups = batches_of(texts)
    assert [len(group) for group in groups] == [100, 100, 50]
    assert [text for group in groups for text in group] == texts
    assert len(batches_of(["x" * 15_000, "y" * 15_000])) == 2
    sizes: list[int] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sizes.append(len(body))
        return httpx.Response(
            200,
            json=[{"translations": [{"text": item["Text"].upper(), "to": "en"}]} for item in body],
        )

    translator = AzureTranslator(
        endpoint="https://api-nam.example.test", api_key="k", transport=httpx.MockTransport(answer)
    )
    assert translator.translate(texts=texts, to="en") == [text.upper() for text in texts]
    assert sizes == [100, 100, 50]


def test_the_text_to_speech_without_settings_is_not_set_up_and_sends_nothing() -> None:
    sent: list[httpx.Request] = []
    speaker = AzureTextToSpeech(endpoint="", api_key="", transport=_sink(sent))
    assert not speaker.configured
    with pytest.raises(NotConnected, match="not set up"):
        speaker.speak(text="Hello.", voice="en-US-JennyNeural")
    assert not AzureTextToSpeech(endpoint="http://insecure.example", api_key="k").configured
    assert sent == []


def test_the_text_to_speech_sends_escaped_ssml_and_returns_the_audio() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"mp3-bytes")

    speaker = AzureTextToSpeech(
        endpoint="https://eastus.tts.example.test/",
        api_key="test-key",
        transport=httpx.MockTransport(answer),
    )
    audio = speaker.speak(text='Take <1> tablet & rest "today".', voice="es-US-PalomaNeural")
    assert audio == b"mp3-bytes"
    (request,) = seen
    assert request.url.path == "/cognitiveservices/v1"
    assert request.headers["Ocp-Apim-Subscription-Key"] == "test-key"
    assert request.headers["Content-Type"] == "application/ssml+xml"
    assert request.headers["X-Microsoft-OutputFormat"].endswith("mp3")
    body = request.content.decode("utf-8")
    assert "Take &lt;1&gt; tablet &amp; rest" in body
    assert "<1>" not in body
    assert "xml:lang='es-US'" in body and "name='es-US-PalomaNeural'" in body


def test_the_ssml_refuses_a_voice_name_that_could_carry_markup() -> None:
    with pytest.raises(NotConnected):
        ssml_of("Hello.", "x'><break/>")
    with pytest.raises(NotConnected):
        ssml_of("Hello.", "")
    assert "\x01" not in ssml_of("a\x01b", "en-US-JennyNeural")


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, NotConnected), (403, NotConnected), (429, NoAnswer), (500, NoAnswer)],
)
def test_the_text_to_speech_turns_refusals_into_plain_errors(
    status: int, error: type[Exception]
) -> None:
    speaker = AzureTextToSpeech(
        endpoint="https://eastus.tts.example.test",
        api_key="k",
        transport=httpx.MockTransport(lambda _r: httpx.Response(status)),
    )
    with pytest.raises(error):
        speaker.speak(text="Hello.", voice="en-US-JennyNeural")
    empty = AzureTextToSpeech(
        endpoint="https://eastus.tts.example.test",
        api_key="k",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"")),
    )
    with pytest.raises(NoAnswer):
        empty.speak(text="Hello.", voice="en-US-JennyNeural")


def test_the_speech_adapter_can_be_given_the_languages_of_the_visit() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"phrases": []})

    speech = AzureSpeechToText(
        endpoint="https://speech.example.test",
        api_key="k",
        transport=httpx.MockTransport(answer),
    )
    speech.transcribe(audio=b"a", content_type="audio/webm")
    speech.transcribe(audio=b"a", content_type="audio/webm", locales=["es-US", "en-US", "es-US"])
    assert b'"locales": ["en-US"]' in seen[0].content
    assert b'"locales": ["es-US", "en-US"]' in seen[1].content


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_a_busy_or_failing_service_is_reported_as_not_answering(status: int) -> None:
    translator = AzureTranslator(
        endpoint="https://api-nam.example.test",
        api_key="k",
        transport=httpx.MockTransport(lambda _r: httpx.Response(status)),
    )
    with pytest.raises(NoAnswer, match="did not answer"):
        translator.translate(texts=["Hello."], to="es")
    speaker = AzureTextToSpeech(
        endpoint="https://eastus.tts.example.test",
        api_key="k",
        transport=httpx.MockTransport(lambda _r: httpx.Response(status)),
    )
    with pytest.raises(NoAnswer, match="did not answer"):
        speaker.speak(text="Hello.", voice="en-US-JennyNeural")


def test_nothing_said_or_heard_reaches_the_logs() -> None:
    words = "Secretwords about the rash"
    audio = b"SECRETAUDIO"
    key = "secret-key-123"

    def good(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/translate":
            return httpx.Response(200, json=[{"translations": [{"text": "Secrettranslated"}]}])
        return httpx.Response(200, content=audio)

    def broken(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text=words)

    with capture_logs() as logs:
        for transport in (httpx.MockTransport(good), httpx.MockTransport(broken)):
            translator = AzureTranslator(
                endpoint="https://api-nam.example.test", api_key=key, transport=transport
            )
            speaker = AzureTextToSpeech(
                endpoint="https://eastus.tts.example.test", api_key=key, transport=transport
            )
            for call in (
                lambda t=translator: t.translate(texts=[words], to="es"),
                lambda s=speaker: s.speak(text=words, voice="es-US-PalomaNeural"),
            ):
                with contextlib.suppress(NoAnswer):
                    call()
    assert logs
    seen = repr(logs)
    for secret in ("Secretwords", "Secrettranslated", "SECRETAUDIO", key, "rash"):
        assert secret not in seen


def test_a_dialect_voice_name_is_accepted() -> None:
    ssml = ssml_of("Hello.", "zh-CN-henan-YundengNeural")
    assert "xml:lang='zh-CN'" in ssml and "name='zh-CN-henan-YundengNeural'" in ssml
    for bad in ("zh-CN-henan-Yun'><x/>", "zh-CN", "a-b-c-d-e-f"):
        with pytest.raises(NotConnected):
            ssml_of("Hello.", bad)
