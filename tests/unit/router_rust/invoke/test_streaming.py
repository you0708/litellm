import asyncio
from collections.abc import AsyncIterator, Iterator
from types import MappingProxyType
from typing import Final

import pytest

from litellm.router_config import build_router_config
from litellm.router_python_host import python_host
from litellm.router_rust.core import RustCore
from litellm.router_rust.invoke.streaming import StreamAttempt, wrap_anthropic_stream, wrap_responses_stream
from tests.unit.test_router.core.scripted_host import deployment
from tests.unit.test_router.core.streaming_helpers import Event, ScriptedResponsesStream


class _PausedResponsesStream(ScriptedResponsesStream):
    def __init__(self, release: asyncio.Event, paused: asyncio.Event) -> None:
        super().__init__((Event("response.created"), Event("response.completed")), None, "gpt", "openai", None)
        self.release: Final = release
        self.paused: Final = paused

    async def __anext__(self) -> object:
        if self._index == 1:
            self.paused.set()
            await self.release.wait()
        return await super().__anext__()


@pytest.mark.parametrize(
    ("retries", "fallback", "window_fallback", "live"),
    (
        (0, False, None, True),
        (1, False, None, False),
        (0, True, None, False),
        (0, False, {"other": ["backup"]}, True),
        (0, False, {"gpt": []}, True),
        (0, False, {"gpt": ["backup"]}, False),
    ),
)
@pytest.mark.asyncio
async def test_responses_lifecycle_is_live_only_when_no_recovery_can_replace_it(
    retries: int, fallback: bool, window_fallback: dict[str, list[str]] | None, live: bool
) -> None:
    core: Final = RustCore.build(
        build_router_config(
            {
                "model_list": [deployment("gpt", "primary"), deployment("backup", "secondary")],
                "num_retries": retries,
                "fallbacks": [{"gpt": ["backup"]}] if fallback else [],
                "context_window_fallbacks": [window_fallback] if window_fallback is not None else [],
            }
        ),
        python_host,
    )
    attempt: Final = StreamAttempt(
        core=core,
        op="aresponses",
        request=MappingProxyType({"model": "gpt", "stream": True}),
        kwargs=MappingProxyType({"stream": True}),
        group="gpt",
        order=None,
        depth=0,
        level=0,
        deployment_id="primary",
        attempted_retries=0,
    )
    release: Final = asyncio.Event()
    paused: Final = asyncio.Event()
    source: Final = _PausedResponsesStream(release, paused)
    stream: Final = wrap_responses_stream(attempt, source)
    first: Final = asyncio.ensure_future(anext(stream))
    waiting: Final = asyncio.ensure_future(paused.wait())
    try:
        done, _ = await asyncio.wait((first, waiting), return_when=asyncio.FIRST_COMPLETED)
        assert (first in done) is live
        release.set()
        assert (await first).type == "response.created"
        assert [event.type async for event in stream] == ["response.completed"]
    finally:
        release.set()
        waiting.cancel()
        await asyncio.gather(first, waiting, return_exceptions=True)
        await stream.aclose()
        core.retire()
    assert source.closed


@pytest.fixture
def stream_attempt() -> Iterator[StreamAttempt]:
    core: Final = RustCore.build(build_router_config(MappingProxyType({"model_list": []})), python_host)
    yield StreamAttempt(
        core=core,
        op="anthropic_messages",
        request=MappingProxyType({"model": "claude"}),
        kwargs=MappingProxyType({"stream": True}),
        group="claude",
        order=None,
        depth=0,
        level=0,
        deployment_id=None,
        attempted_retries=0,
    )
    core.retire()


@pytest.mark.asyncio
async def test_a_deeply_nested_line_with_a_usage_key_does_not_end_the_messages_stream(stream_attempt: StreamAttempt):
    frames: Final = (
        b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":7}}}\n\n',
        b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,'
        b'"delta":{"type":"text_delta","text":"hi"}}\n\n',
        b'event: message_delta\ndata: {"type":"message_delta","usage":' + b"[" * 100_000 + b"]" * 100_000 + b"}\n\n",
        b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
        b'"usage":{"output_tokens":5}}\n\n',
        b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
    )

    async def upstream() -> AsyncIterator[bytes]:
        for frame in frames:
            yield frame

    relayed: Final = b"".join([chunk async for chunk in wrap_anthropic_stream(stream_attempt, upstream())])

    assert relayed == b"".join(frames)
