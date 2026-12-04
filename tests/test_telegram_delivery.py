import asyncio
import logging

import pytest

from brain.telegram import delivery as d

TOKEN = "999:TOP-SECRET"


def run(c):
    return asyncio.run(c)


class Resp:
    def __init__(self, code=200, body=None):
        self.status_code = code
        self.is_success = 200 <= code < 300
        self._b = body or {}

    def json(self):
        return self._b


class Client:
    def __init__(self, responses=()):
        self.responses, self.calls = list(responses), []

    async def post(self, url, **kw):
        self.calls.append((url, kw["json"]))
        r = self.responses.pop(0) if self.responses else Resp()
        if isinstance(r, Exception):
            raise r
        return r


async def nosleep(_):
    return None


def texts(c):
    return [p["text"] for _, p in c.calls]


def send(c, text, **kw):
    return run(d.send_text(c, TOKEN, 1, text, sleep=nosleep, **kw))


def test_simple_send_uses_formatter_and_html():
    c = Client()
    r = send(c, "hello **x**", formatter=lambda t: t.replace("**", "<b>", 1))
    assert r.ok and c.calls[0][1]["parse_mode"] == "HTML" and "<b>" in c.calls[0][1]["text"]


def test_long_text_split_in_order_below_limit():
    text = "\n\n".join(f"paragraph {i} " + "x" * 800 for i in range(12))
    c = Client()
    r = send(c, text, limit=3600)
    assert r.ok and r.parts_total == r.parts_sent == len(c.calls) > 2
    assert all(len(t) <= 3600 for t in texts(c))
    assert "".join(texts(c)) == text


def test_parse_error_retries_as_plain_text():
    c = Client([Resp(400, {"ok": False, "description": "Bad Request: can't parse entities in message text"})])
    r = send(c, "a_b_c <weird", formatter=lambda t: "<b>" + t)
    assert r.ok and len(c.calls) == 2
    assert "parse_mode" not in c.calls[1][1] and c.calls[1][1]["text"] == "a_b_c <weird"


def test_honours_429_retry_after():
    waits = []

    async def sleep(s):
        waits.append(s)
    c = Client([Resp(429, {"parameters": {"retry_after": 4}}), Resp()])
    assert run(d.send_text(c, TOKEN, 1, "hi", sleep=sleep)).ok and waits == [4.0]


def test_retry_after_is_capped():
    waits = []

    async def sleep(s):
        waits.append(s)
    c = Client([Resp(429, {"parameters": {"retry_after": 9999}}), Resp()])
    run(d.send_text(c, TOKEN, 1, "hi", sleep=sleep))
    assert waits == [d.MAX_RETRY_AFTER]


def test_server_errors_and_network_errors_are_bounded():
    c = Client([Resp(502)] * 10)
    r = send(c, "hi")
    assert not r.ok and len(c.calls) == d.MAX_ATTEMPTS
    c2 = Client([RuntimeError("down")] * 10)
    assert not send(c2, "hi").ok and len(c2.calls) == d.MAX_ATTEMPTS


def test_client_errors_are_not_retried():
    c = Client([Resp(403, {"description": "bot was blocked by the user"})])
    r = send(c, "hi")
    assert not r.ok and len(c.calls) == 1 and r.last_response.status_code == 403


@pytest.mark.parametrize("empty", ["", "   ", None, "\n\n"])
def test_never_sends_empty_text(empty):
    c = Client()
    assert send(c, empty).ok
    assert texts(c) == [d.EMPTY_FALLBACK]


def test_formatter_crash_falls_back_to_plain(caplog):
    def boom(_):
        raise ValueError("bad markdown")
    c = Client()
    with caplog.at_level(logging.ERROR, logger="aria"):
        assert send(c, "hello", formatter=boom).ok
    assert c.calls[0][1] == {"chat_id": 1, "text": "hello"}


def test_token_never_logged_on_failure(caplog):
    c = Client([RuntimeError(f"timeout calling bot{TOKEN}")] * 5)
    with caplog.at_level(logging.DEBUG, logger="aria"):
        send(c, "hi")
    assert TOKEN not in caplog.text


def test_typing_indicator_never_raises():
    run(d.send_typing(Client([RuntimeError("x")]), TOKEN, 1))
    c = Client()
    run(d.send_typing(c, TOKEN, 1))
    assert c.calls[0][0].endswith("/sendChatAction") and c.calls[0][1]["action"] == "typing"
