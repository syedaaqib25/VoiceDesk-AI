"""Generate business content only. Routing and activation stay operator-controlled."""

import json
import math
import re
from collections.abc import Callable

from google import genai
from google.genai import types

from app.models import PlaybookCreate, PlaybookGenerateRequest
from app.seed import CURATED_VOICES

VOICES = [voice.voice_name for voice in CURATED_VOICES]
FIELDS = (
    "name",
    "industry",
    "business_name",
    "greeting",
    "system_prompt",
    "faq_json",
    "avg_ticket_value",
    "currency",
    "open_hour",
    "close_hour",
    "slot_minutes",
    "voice_name",
    "language_code",
)


class GenerationError(Exception):
    """Provider unavailable or invalid content."""


def generate_json(api_key: str, prompt: str) -> str:
    properties = PlaybookCreate.model_json_schema()["properties"]
    fields = {key: {"type": properties[key]["type"]} for key in FIELDS}
    fields["voice_name"]["enum"] = VOICES
    fields["language_code"]["description"] = "auto for multilingual speech or a BCP-47 locale"
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_json_schema={"type": "object", "properties": fields, "required": list(FIELDS)},
        system_instruction=(
            "Design an appointment receptionist from the business brief. Provide a short agent "
            "name, industry and business name (each 2-80 chars), a greeting (5-500 chars), "
            "and a spoken-call system_prompt (10-4000 chars). Require booking tools before "
            "confirming appointments. faq_json must be a JSON-encoded object string of questions "
            "and answers. Use a positive average ticket estimate, ISO currency code (default INR), "
            "integer local hours 0 <= open_hour < close_hour <= 24, slot_minutes 15-120, "
            "and language_code. For bilingual, multilingual, code-switching or auto-detect briefs "
            "(for example, 'Speak English and Hindi'), set language_code to 'auto'. Write one "
            "short greeting in the preferred opening language and a system_prompt that follows "
            "the caller's language and switches naturally. For one requested language use its "
            "exact BCP-47 locale (e.g. Hindi hi-IN, Mexican Spanish es-MX, Tamil ta-IN), retaining "
            "any explicit locale. Write the greeting and system_prompt in that language. Default "
            "to en-IN if unspecified. Never invent contact or payment details."
        ),
    )
    with genai.Client(api_key=api_key) as client:
        response = client.models.generate_content(
            model="gemini-2.5-flash", contents=prompt, config=config
        )
        return response.text or ""


def generate_playbook(
    api_key: str,
    request: PlaybookGenerateRequest,
    generator: Callable[[str, str], str] | None = None,
) -> PlaybookCreate:
    try:
        raw = (generator or generate_json)(api_key, request.prompt)
    except Exception as exc:
        raise GenerationError from exc
    try:
        data = json.loads(raw)
        content = {
            key: data[key].strip() if isinstance(data[key], str) else data[key] for key in FIELDS
        }
        slug = re.sub("[^a-z0-9]+", "-", content["business_name"].lower())[:63].strip("-")
        playbook = PlaybookCreate.model_validate(
            {
                **content,
                "slug": slug if len(slug) > 1 else "agent",
                "handoff_number": (request.handoff_number or "").strip(),
                "activate": request.activate,
            },
            strict=True,
        )
        if (
            playbook.voice_name not in VOICES
            or playbook.close_hour <= playbook.open_hour
            or not isinstance(json.loads(playbook.faq_json), (dict, list))
            or not re.fullmatch("[a-zA-Z]{3}", playbook.currency)
            or not math.isfinite(playbook.avg_ticket_value)
        ):
            raise GenerationError
        return playbook
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise GenerationError from exc
