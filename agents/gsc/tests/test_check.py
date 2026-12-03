import httpx
import pytest

from gsc_agent import server
from gsc_agent.server import check_login

KEY = '{"type": "service_account", "client_email": "reader@example.invalid"}'
SITE = "sc-domain:example.com"
VALUES = {"GOOGLE_SA_JSON": KEY, "GSC_SITE": SITE}


def console(status, body):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


class Minted:
    """The token step, without Google: what it was given, and what it does."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.outcome: str | Exception = "ya29.token"


@pytest.fixture
def minted(monkeypatch):
    state = Minted()

    def provider(path, scopes):
        def provide():
            with open(path, encoding="utf-8") as handle:
                state.calls.append({"path": path, "key": handle.read(), "scopes": tuple(scopes)})
            if isinstance(state.outcome, Exception):
                raise state.outcome
            return state.outcome

        return provide

    monkeypatch.setattr(server, "service_account_token_provider", provider)
    return state


def test_the_check_mints_a_token_and_asks_for_the_property(minted, tmp_path):
    client, seen = console(200, {"siteUrl": SITE, "permissionLevel": "siteRestrictedUser"})
    answer = check_login(VALUES, client, key_dir=tmp_path)
    assert answer["state"] == "ok" and SITE in answer["detail"]
    assert [str(r.url) for r in seen] == [
        "https://searchconsole.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.com"]
    assert seen[0].headers["authorization"] == "Bearer ya29.token"
    assert minted.calls[0]["key"] == KEY
    assert minted.calls[0]["scopes"] == ("https://www.googleapis.com/auth/webmasters.readonly",)


def test_the_private_copy_of_the_key_is_removed(minted, tmp_path):
    client, _ = console(200, {})
    check_login(VALUES, client, key_dir=tmp_path)
    assert minted.calls and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("missing", ["GOOGLE_SA_JSON", "GSC_SITE"])
def test_a_missing_value_is_refused_without_asking_google(minted, tmp_path, missing):
    client, seen = console(200, {})
    values = {k: v for k, v in VALUES.items() if k != missing}
    answer = check_login(values, client, key_dir=tmp_path)
    assert answer["state"] == "refused" and missing in answer["detail"]
    assert minted.calls == [] and seen == []


def test_a_value_that_is_not_a_key_is_refused_without_asking_google(minted, tmp_path):
    minted.outcome = ValueError("Service account info was not in the expected format")
    client, seen = console(200, {})
    answer = check_login({**VALUES, "GOOGLE_SA_JSON": "{}"}, client, key_dir=tmp_path)
    assert answer["state"] == "refused" and "not a service-account key" in answer["detail"]
    assert seen == [] and list(tmp_path.iterdir()) == []


def test_text_that_is_neither_a_key_nor_a_key_file_is_refused(minted, tmp_path):
    client, seen = console(200, {})
    assert check_login({**VALUES, "GOOGLE_SA_JSON": "not-a-key"}, client, key_dir=tmp_path)["state"] == "refused"
    assert minted.calls == [] and seen == []


def test_a_key_google_refuses_is_refused(minted, tmp_path):
    minted.outcome = RuntimeError("('invalid_grant: Invalid JWT Signature.', {'error': 'invalid_grant'})")
    client, _ = console(200, {})
    assert check_login(VALUES, client, key_dir=tmp_path)["state"] == "refused"


def test_a_wrong_clock_is_not_a_refusal(minted, tmp_path):
    minted.outcome = RuntimeError("('invalid_grant: Invalid JWT: Token must be a short-lived token (60 minutes)', {})")
    client, _ = console(200, {})
    assert check_login(VALUES, client, key_dir=tmp_path)["state"] == "unreachable"


def test_google_unreachable_while_minting_is_not_a_refusal(minted, tmp_path):
    minted.outcome = RuntimeError("TransportError: Connection aborted")
    client, _ = console(200, {})
    assert check_login(VALUES, client, key_dir=tmp_path)["state"] == "unreachable"


def test_a_service_account_not_added_to_the_property_is_refused_with_the_fix(minted, tmp_path):
    client, _ = console(403, {"error": {"code": 403, "message": f"User does not have sufficient permission for site '{SITE}'.",
                                        "errors": [{"reason": "forbidden"}]}})
    answer = check_login(VALUES, client, key_dir=tmp_path)
    assert answer["state"] == "refused" and "Users and permissions" in answer["detail"]


def test_search_console_refusing_the_token_is_refused(minted, tmp_path):
    client, _ = console(401, {"error": {"code": 401, "message": "Request had invalid authentication credentials."}})
    assert check_login(VALUES, client, key_dir=tmp_path)["state"] == "refused"


@pytest.mark.parametrize("status,body", [(403, {"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}),
                                         (403, {"error": {"code": 403, "status": "RESOURCE_EXHAUSTED"}}),
                                         (429, {}), (500, {}), (404, {})])
def test_a_busy_or_odd_answer_is_not_a_refusal(minted, tmp_path, status, body):
    client, _ = console(status, body)
    assert check_login(VALUES, client, key_dir=tmp_path)["state"] == "unreachable"


def test_main_serves_the_check(monkeypatch):
    got = {}
    monkeypatch.setattr(server, "serve", lambda *args, **kwargs: got.update(kwargs))
    server.main()
    assert got["check"] is check_login
