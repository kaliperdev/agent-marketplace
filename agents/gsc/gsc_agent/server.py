"""Google Search Console as its own MCP server (catalog kind "mcp", agent id gsc).

GOOGLE_SA_JSON is the service account's key: the client's settings service
passes the key file's CONTENTS (a path on that server means nothing in here),
which are written to a private file for Google's library. A path still works,
for running this by hand. GSC_SITE is the property as Search Console names it.

The key and token code is copied from agents/gdrive on purpose: agent_kit has no
Google dependency, and each agent carries its own, as gdocs and gdrive do.

  python -m gsc_agent.server
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from urllib.parse import quote

import httpx

from agent_kit import login
from agent_kit.mcp_server import serve
from agent_kit.settings import credential, missing
from gsc_agent.searchconsole import API, SCOPE, SearchConsole, refusal_message
from gsc_agent.tools import make_gsc_tools

HTTP_TIMEOUT_SECONDS = 30.0


def key_path(value: str, key_dir: Path | None = None) -> str:
    """A path to the key: the value itself, or a private file holding it."""
    if not value.lstrip().startswith("{"):
        return value
    handle, path = tempfile.mkstemp(prefix="sa-", suffix=".json", dir=key_dir)
    with os.fdopen(handle, "w", encoding="utf-8") as out:  # mkstemp makes it 0600
        out.write(value)
    return path


def service_account_token_provider(sa_json_path: str, scopes: Sequence[str]) -> Callable[[], str]:
    """Mint access tokens from a service-account key file for the given scopes."""

    # Built once and refreshed only when expired (tokens last an hour).
    held: dict = {}

    def provide() -> str:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account

        credentials = held.get("credentials")
        if credentials is None:
            with open(sa_json_path, encoding="utf-8") as handle:
                info = json.load(handle)
            credentials = held["credentials"] = service_account.Credentials.from_service_account_info(
                info, scopes=list(scopes))
        if not credentials.valid:
            credentials.refresh(Request())
        return str(credentials.token)

    return provide


def build_tools(env: Mapping[str, str], client: httpx.Client | None = None,
                key_dir: Path | None = None) -> tuple[list, str | None]:
    """The tools, or none and why."""
    problem = missing(env, ["GOOGLE_SA_JSON", "GSC_SITE"])
    if problem:
        return [], problem
    client = client or httpx.Client(timeout=HTTP_TIMEOUT_SECONDS)
    token_provider = service_account_token_provider(key_path(credential(env, "GOOGLE_SA_JSON"), key_dir), (SCOPE,))
    console = SearchConsole(client, token_provider, credential(env, "GSC_SITE"))
    return list(make_gsc_tools(console)), None


# Google's answers that mean the key itself is refused, wherever they appear in
# the error google-auth raises while minting a token. (As in agents/gdrive.)
REFUSALS = ("invalid_grant", "invalid_client", "unauthorized_client")
# Google's invalid_grant when this server's clock is off: the key may be fine.
WRONG_CLOCK = "Token must be a short-lived token"
# A 403 with one of these reasons is a limit, not a refusal.
LIMITS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "quotaExceeded",
                    "RATE_LIMIT_EXCEEDED", "RESOURCE_EXHAUSTED"})


def _reasons(response: httpx.Response) -> set[str]:
    """Every reason Google gives: the older `errors[].reason`, the newer
    `details[].reason`, and the newer `status` word."""
    try:
        error = response.json()["error"]
        found = {str(item.get("reason")) for key in ("errors", "details") for item in (error.get(key) or [])
                 if isinstance(item, dict) and item.get("reason")}
        if error.get("status"):
            found.add(str(error["status"]))
        return found
    except (ValueError, KeyError, TypeError, AttributeError):
        return set()


def check_login(values: Mapping[str, str], client: httpx.Client | None = None,
                key_dir: Path | None = None) -> dict[str, str]:
    """Mint a token from the key, then ask Search Console for the property: one
    token request and one Search Console request. That answers both whether
    Google takes the key and whether the service account is a user on the
    property. The private copy of the key is removed afterwards."""
    problem = missing(values, ["GOOGLE_SA_JSON", "GSC_SITE"])
    if problem:
        return login.result(login.REFUSED, problem)
    value = credential(values, "GOOGLE_SA_JSON")
    if not value.lstrip().startswith("{") and not Path(value).is_file():
        return login.result(login.REFUSED, "GOOGLE_SA_JSON is not a service-account key")
    path = key_path(value, key_dir)
    try:
        try:
            token = service_account_token_provider(path, (SCOPE,))()
        except Exception as error:  # noqa: BLE001 - sorted below; never raised out of a check
            said = f"{type(error).__name__}: {error}"
            if WRONG_CLOCK in said:
                return login.result(login.UNREACHABLE, f"Google doubts this server's clock, not the key: {said}")
            if any(code in said for code in REFUSALS):
                return login.result(login.REFUSED, f"Google refused this key ({said})")
            if isinstance(error, (ValueError, KeyError)):
                return login.result(login.REFUSED, f"GOOGLE_SA_JSON is not a service-account key ({said})")
            return login.result(login.UNREACHABLE, f"could not get a token from Google: {said}")
    finally:
        if path != value:
            Path(path).unlink(missing_ok=True)
    site = credential(values, "GSC_SITE")
    with login.http(client) as http:
        response = http.get(f"{API}/webmasters/v3/sites/{quote(site, safe='')}",
                            headers={"authorization": f"Bearer {token}"})
    if response.status_code == 200:
        return login.result(login.OK, f"Google took this key, and it can read {site}")
    limit = _reasons(response) & LIMITS
    if response.status_code == 403 and limit:
        return login.result(login.UNREACHABLE, f"Google's {sorted(limit)[0]} limit was hit; try again later")
    if response.status_code in (401, 403):
        return login.result(login.REFUSED, refusal_message(response, site))
    return login.from_status("Search Console", response, refused=())


def main() -> None:
    tools, problem = build_tools(os.environ)
    serve(tools, int(os.environ.get("PORT") or 8080), problem, name="gsc", check=check_login)


if __name__ == "__main__":
    main()
