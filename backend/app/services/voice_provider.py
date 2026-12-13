"""Provider-neutral voice session boundary. The caller owns the SDK client."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Literal, Protocol

from google import genai
from google.genai import types
from google.genai.live import AsyncSession

from app.services.voice_tools import TOOLS


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict
    id: str | None


@dataclass(frozen=True)
class VoiceEvent:
    kind: Literal[
        "audio",
        "caller_transcript",
        "agent_transcript",
        "interrupted",
        "tool_call",
        "turn_complete",
        "tool_cancelled",
    ]
    data: bytes | str | ToolCall | None = None


class VoiceSession(Protocol):
    async def send_text(self, text: str) -> None: ...
    async def send_audio(self, pcm16k: bytes) -> None: ...
    async def send_tool_result(self, call: ToolCall, result: dict) -> None: ...
    def receive_turn(self) -> AsyncIterator[VoiceEvent]: ...


class VoiceProvider(Protocol):
    async def send_text(self, text: str) -> None: ...
    def connect(
        self,
        instruction: str,
        *,
        voice_name: str | None = None,
        language_code: str | None = None,
    ) -> AbstractAsyncContextManager[VoiceSession]: ...


class GeminiSession:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def send_text(self, text: str) -> None:
        await self.session.send_realtime_input(text=text)

    async def send_audio(self, pcm16k: bytes) -> None:
        await self.session.send_realtime_input(
            audio=types.Blob(data=pcm16k, mime_type="audio/pcm;rate=16000")
        )

    async def send_tool_result(self, call: ToolCall, result: dict) -> None:
        await self.session.send_tool_response(
            function_responses=[types.FunctionResponse(id=call.id, name=call.name, response=result)]
        )

    async def receive_turn(self) -> AsyncIterator[VoiceEvent]:
        async for message in self.session.receive():
            content = message.server_content
            if content:
                if content.interrupted:
                    yield VoiceEvent("interrupted")
                if content.input_transcription and content.input_transcription.text:
                    yield VoiceEvent("caller_transcript", content.input_transcription.text)
                if content.output_transcription and content.output_transcription.text:
                    yield VoiceEvent("agent_transcript", content.output_transcription.text)
                if content.model_turn and not content.interrupted:
                    for part in content.model_turn.parts or []:
                        blob = part.inline_data
                        if blob and blob.data and blob.mime_type == "audio/pcm;rate=24000":
                            yield VoiceEvent("audio", blob.data)
            if message.tool_call_cancellation:
                for call_id in message.tool_call_cancellation.ids or []:
                    yield VoiceEvent("tool_cancelled", call_id)
            if message.tool_call:
                for call in message.tool_call.function_calls or []:
                    if call.name:
                        yield VoiceEvent("tool_call", ToolCall(call.name, call.args or {}, call.id))
            if content and content.turn_complete:
                yield VoiceEvent("turn_complete")


def build_speech_config(
    voice_name: str | None = None,
    language_code: str | None = None,
) -> types.SpeechConfig | None:
    """Build Gemini Live speech configuration when voice or language is customized."""
    clean_voice = (voice_name or "").strip()
    clean_lang = (language_code or "").strip()
    # Leave the locale unset for native cross-lingual Live speech.
    if clean_lang.lower() in {"auto", "multi"}:
        clean_lang = ""
    if not clean_voice and not clean_lang:
        return None
    voice_cfg = (
        types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=clean_voice)
        )
        if clean_voice
        else None
    )
    if not clean_lang:
        return types.SpeechConfig(voice_config=voice_cfg)
    return types.SpeechConfig(voice_config=voice_cfg, language_code=clean_lang)


class GeminiLiveProvider:
    def __init__(self, client: genai.Client, model: str):
        self.client = client
        self.model = model
        self._active: GeminiSession | None = None

    async def send_text(self, text: str) -> None:
        if self._active is None:
            raise RuntimeError("No live Gemini session")
        await self._active.send_text(text)

    @asynccontextmanager
    async def connect(
        self,
        instruction: str,
        *,
        voice_name: str | None = None,
        language_code: str | None = None,
    ) -> AsyncIterator[VoiceSession]:
        functions = [
            types.FunctionDeclaration(
                name=name, description=description, parameters_json_schema=args.model_json_schema()
            )
            for name, (args, description) in TOOLS.items()
        ]
        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=instruction,
            speech_config=build_speech_config(voice_name, language_code),
            tools=[types.Tool(function_declarations=functions)],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )
        async with self.client.aio.live.connect(model=self.model, config=config) as session:
            if self._active is not None:
                raise RuntimeError("Use a separate provider per call")
            self._active = GeminiSession(session)
            try:
                yield self._active
            finally:
                self._active = None
