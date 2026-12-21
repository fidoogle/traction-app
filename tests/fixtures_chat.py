"""A stand-in for the Anthropic client: it plays back messages we script, using the SDK's
own message types, and records what it was sent. No network, no key."""

import copy

from anthropic.types import Message, TextBlock, ThinkingBlock, ToolUseBlock, Usage


def _message(content, stop, usage=(10, 5, 0, 0)):
    return Message(
        id="msg_test", type="message", role="assistant", model="claude-sonnet-5-5",
        content=content, stop_reason=stop, stop_sequence=None,
        usage=Usage(input_tokens=usage[0], output_tokens=usage[1],
                    cache_read_input_tokens=usage[2], cache_creation_input_tokens=usage[3]),
    )


def says(text, stop="end_turn", **kw):
    return _message([TextBlock(type="text", text=text, citations=None)], stop, **kw)


def calls(*tool_calls, text=None, thinking=False, **kw):
    """An assistant turn that asks for tools: calls("search_rocks", {...}) pairs."""
    content = []
    if thinking:
        content.append(ThinkingBlock(type="thinking", thinking="", signature="sig-123"))
    if text:
        content.append(TextBlock(type="text", text=text, citations=None))
    for n, (name, args) in enumerate(tool_calls):
        content.append(ToolUseBlock(type="tool_use", id=f"toolu_{n}_{name}", name=name, input=args))
    return _message(content, "tool_use", **kw)


class _Stream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        for block in self.message.content:
            if block.type == "text":
                mid = len(block.text) // 2
                yield block.text[:mid]
                yield block.text[mid:]

    def get_final_message(self):
        return self.message


class FakeClient:
    """`script` items are messages to return, or exceptions to raise, in order."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests = []
        self.messages = self

    def create(self, **params):
        """The non-streaming call (the Dashboard briefing uses it)."""
        self.requests.append(copy.deepcopy(params))
        if not self.script:
            raise AssertionError("the assistant was asked for more than the test scripted")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def stream(self, **params):
        self.requests.append(copy.deepcopy(params))
        if not self.script:
            raise AssertionError("the assistant was asked for more than the test scripted")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Stream(item)
