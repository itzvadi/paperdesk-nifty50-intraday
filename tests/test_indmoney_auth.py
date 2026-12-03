import json
from datetime import datetime, timedelta

import pytest

from paperdesk import cli, indmoney_auth
from paperdesk.engine import IST
from paperdesk.indmoney_auth import TokenError, TokenManager, next_reset, totp

SERVICE_TOKEN = "paperdesk-indmoney-token"
DUMMY_TOKEN = "dummy-token-value-123"


class FakeSecrets:
    def __init__(self):
        self.d = {
            "paperdesk-indmoney-client-id": "dummy-client",
            "paperdesk-indmoney-mpin": "000000",
            "paperdesk-indmoney-totp": "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
        }

    def get(self, service):
        return self.d.get(service)

    def set(self, service, value):
        self.d[service] = value

    def delete(self, service):
        self.d.pop(service, None)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class Post:
    def __init__(self, status=200, body=None):
        self.calls = []
        self.status = status
        self.body = {"token": DUMMY_TOKEN, "expires_in": 86400} if body is None else body

    def __call__(self, url, headers, body):
        self.calls.append((url, headers, body))
        return self.status, self.body


def make(tmp_path, post=None, t=None):
    s, c = FakeSecrets(), Clock(t or datetime(2026, 12, 3, 9, 0, 0, tzinfo=IST))
    p = post or Post()
    return TokenManager(s, p, tmp_path, c), s, p, c


def test_totp_matches_rfc6238_vector():
    assert totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59) == "287082"


def test_reset_is_next_0700_ist():
    d = datetime(2026, 12, 3, 6, 59, tzinfo=IST)
    assert next_reset(d) == datetime(2026, 12, 3, 7, 0, tzinfo=IST)
    d = datetime(2026, 12, 3, 7, 0, tzinfo=IST)
    assert next_reset(d) == datetime(2026, 12, 4, 7, 0, tzinfo=IST)


def test_cached_token_is_reused_without_a_call(tmp_path):
    m, s, p, c = make(tmp_path)
    s.set(SERVICE_TOKEN, json.dumps({"token": "T", "expires": (c() + timedelta(hours=1)).isoformat()}))
    assert m.token() == "T"
    assert p.calls == []


def test_missing_cache_generates_once_and_stores(tmp_path):
    m, s, p, c = make(tmp_path)
    assert m.token() == DUMMY_TOKEN
    assert len(p.calls) == 1
    url, headers, body = p.calls[0]
    assert url.endswith("/generate/token") and headers["x-api-key"] == "dummy-client"
    assert set(body) == {"mpin", "totp"}
    stored = json.loads(s.get(SERVICE_TOKEN))
    assert stored["token"] == DUMMY_TOKEN
    assert datetime.fromisoformat(stored["expires"]) == min(next_reset(c()), c() + timedelta(seconds=86400))
    assert m.token() == DUMMY_TOKEN and len(p.calls) == 1


def test_cache_expired_at_0700_generates_again(tmp_path):
    m, s, p, c = make(tmp_path, t=datetime(2026, 12, 3, 6, 50, tzinfo=IST))
    m.token()
    c.t = datetime(2026, 12, 3, 7, 1, tzinfo=IST)
    m.token()
    assert len(p.calls) == 2


def test_rejected_code_is_not_retried_and_blocks_15_minutes(tmp_path):
    m, s, p, c = make(tmp_path, post=Post(status=401, body={"error": "bad"}))
    with pytest.raises(TokenError):
        m.token()
    assert len(p.calls) == 1
    c.advance(minutes=5)
    with pytest.raises(TokenError):
        m.token()
    assert len(p.calls) == 1
    c.advance(minutes=11)
    with pytest.raises(TokenError):
        m.token()
    assert len(p.calls) == 2


def test_refuses_a_second_generation_within_60_seconds(tmp_path):
    m, s, p, c = make(tmp_path)
    m.token()
    s.delete(SERVICE_TOKEN)
    c.advance(seconds=30)
    with pytest.raises(TokenError):
        m.token()
    assert len(p.calls) == 1


def test_reply_without_token_field_stores_nothing(tmp_path):
    m, s, p, c = make(tmp_path, post=Post(body={"hello": "x"}))
    with pytest.raises(TokenError):
        m.token()
    assert s.get(SERVICE_TOKEN) is None


def test_error_message_never_contains_secrets(tmp_path):
    m, s, p, c = make(tmp_path, post=Post(status=401, body={"error": "bad 000000 dummy-client"}))
    with pytest.raises(TokenError) as e:
        m.token()
    msg = str(e.value)
    assert "000000" not in msg and "dummy-client" not in msg


def test_status_reports_cache_and_failure(tmp_path):
    m, s, p, c = make(tmp_path)
    assert m.status() == {"cached": False, "expires": None, "last_failure": None}
    m.token()
    assert m.status()["cached"] is True


def test_token_never_in_cli_output(monkeypatch, capsys):
    class M:
        last_source = "generated"

        def token(self):
            return DUMMY_TOKEN

        def status(self):
            return {"cached": True, "expires": "2026-12-04T07:00:00+05:30", "last_failure": None}

    monkeypatch.setattr(cli, "token_manager", lambda: M())
    assert cli.main(["token"]) == 0
    out = capsys.readouterr().out
    assert DUMMY_TOKEN not in out
    assert json.loads(out) == {"ok": True, "source": "generated", "expires": "2026-12-04T07:00:00+05:30"}


def test_module_exposes_generate_endpoint_once():
    assert indmoney_auth.TOKEN_URL == "https://api.indmoney.com/generate/token"


def test_refresh_discards_cache_and_regenerates_once(tmp_path):
    m, s, p, c = make(tmp_path)
    m.token()
    c.advance(minutes=2)
    s.set(SERVICE_TOKEN, json.dumps({"token": "REVOKED", "expires": (c() + timedelta(hours=5)).isoformat()}))
    assert m.refresh() == DUMMY_TOKEN
    assert len(p.calls) == 2


def test_refresh_still_obeys_the_60_second_rule(tmp_path):
    m, s, p, c = make(tmp_path)
    m.token()
    c.advance(seconds=10)
    with pytest.raises(TokenError):
        m.refresh()
    assert len(p.calls) == 1
