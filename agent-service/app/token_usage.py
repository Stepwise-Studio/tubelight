"""Observe compatible JSON and SSE usage without delaying streamed bytes."""
import json
import httpx


class Meter(httpx.AsyncByteStream):
    def __init__(self, source, streaming, settle):
        self.source = source
        self.streaming = streaming
        self.settle = settle

    async def __aiter__(self):
        buffer = bytearray()
        total = None
        done = False
        discard = False
        async for chunk in self.source:
            for part in chunk.splitlines(keepends=True) if self.streaming else (chunk,):
                if len(buffer) + len(part) > 1048576:
                    discard = True
                    buffer.clear()
                if not discard:
                    buffer.extend(part)
                if self.streaming and part.endswith(b"\n"):
                    line = bytes(buffer).strip()
                    buffer.clear()
                    discard = False
                    if line.startswith(b"data:"):
                        data = line[5:].strip()
                        if data == b"[DONE]":
                            # The SDK stops reading as soon as it sees DONE.
                            if not done and total:
                                await self.settle(total)
                            done = True
                        else:
                            total = reported(data) or total
            yield chunk
        if not self.streaming:
            if total := reported(buffer):
                await self.settle(total)

    async def aclose(self):
        await self.source.aclose()


def reported(data):
    try:
        value = json.loads(data)["usage"]["total_tokens"]
    except (TypeError, ValueError, KeyError, RecursionError):
        return None
    return value if type(value) is int and 0 < value < 2**63 else None
