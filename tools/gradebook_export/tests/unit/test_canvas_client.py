"""
Unit tests for gradebook_export's sync CanvasClient. No network calls
are made.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from tools.gradebook_export.canvas_client import CanvasClient
from tools.gradebook_export.exceptions import GradebookCanvasError


def _make_client(**kwargs):
    """Build a client against a fake Canvas host with a fake token."""
    return CanvasClient(base_url="https://test.instructure.com", api_token="fake-token", **kwargs)


def _mock_response(status=200, json_data=None, text="", headers=None):
    """A stand-in requests.Response with the given status, JSON body, text and headers."""
    resp = MagicMock()
    resp.status_code = status
    resp.ok = status < 400
    resp.json.return_value = {} if json_data is None else json_data
    resp.text = text
    resp.headers = headers or {}
    return resp


# ── _raise_for_status ───────────────────────────────────────────────────────

def test_raise_for_status_passes_on_2xx():
    """A 2xx response passes through without raising."""
    CanvasClient._raise_for_status(_mock_response(200))  # should not raise


def test_raise_for_status_raises_on_4xx():
    """A 404 raises GradebookCanvasError carrying the status code."""
    resp = _mock_response(404, json_data={"errors": "Not found"})
    with pytest.raises(GradebookCanvasError) as exc_info:
        CanvasClient._raise_for_status(resp)
    assert exc_info.value.status_code == 404


# ── _next_link ───────────────────────────────────────────────────────────

def test_next_link_returns_url_when_present():
    """The rel="next" URL is pulled out of a Link header."""
    resp = _mock_response(headers={"Link": '<https://canvas.example.edu/api/v1/courses?page=2>; rel="next"'})
    assert CanvasClient._next_link(resp) == "https://canvas.example.edu/api/v1/courses?page=2"


def test_next_link_returns_none_when_absent():
    """A Link header with no next page yields None."""
    resp = _mock_response(headers={"Link": '<https://...>; rel="last"'})
    assert CanvasClient._next_link(resp) is None


# ── has_web_session / post_web ────────────────────────────────────────────

def test_has_web_session_false_without_cookie_and_csrf():
    """A client built with only an API token has no web session."""
    client = _make_client()
    assert client.has_web_session is False


def test_has_web_session_true_when_both_seeded():
    """A client given both a session cookie and CSRF token has a web session."""
    client = _make_client(session_cookie="sess123", csrf_token="csrf123")
    assert client.has_web_session is True


def test_post_web_raises_value_error_without_web_session():
    """post_web refuses to run without a session cookie and CSRF token."""
    client = _make_client()
    with pytest.raises(ValueError, match="session cookie and CSRF token"):
        client.post_web("courses/1/gradebook_csv")


def test_post_web_does_not_attempt_a_login():
    """
    The auth substitution's core guarantee: post_web must never try to
    log in (no CANVAS_USERNAME/CANVAS_PASSWORD support exists at all —
    see config.py) — it just POSTs directly using the cookie/CSRF it
    was constructed with.
    """
    client = _make_client(session_cookie="sess123", csrf_token="csrf123")
    client._session = MagicMock()
    client._session.post.return_value = _mock_response(200, json_data={"ok": True})

    client.post_web("courses/1/gradebook_csv")

    client._session.get.assert_not_called()   # no login-page GET
    client._session.post.assert_called_once()
    _, kwargs = client._session.post.call_args
    assert kwargs["headers"]["X-CSRF-Token"] == "csrf123"


# ── _is_rate_limit / retry-vs-raise distinction (preserved historical fix) ──

def test_is_rate_limit_true_when_body_says_so():
    """A 403 whose body says 'Rate Limit Exceeded' is recognized as throttling."""
    resp = _mock_response(403, text="Rate Limit Exceeded")
    assert CanvasClient._is_rate_limit(resp) is True


def test_is_rate_limit_false_for_generic_permission_denied_body():
    """An ordinary permission-denied 403 is not mistaken for throttling."""
    resp = _mock_response(403, text="You are not authorized to perform this action.")
    assert CanvasClient._is_rate_limit(resp) is False


def test_permission_403_raises_immediately_without_retry():
    """
    A genuine permission-denied 403 (no 'rate limit' text) must raise
    right away, not be retried 5x with exponential backoff — the
    documented historical fix this port preserves.
    """
    client = _make_client()
    client._api_session = MagicMock()
    client._api_session.request.return_value = _mock_response(
        403, text="You are not authorized to perform this action.",
    )

    with patch("time.sleep") as sleep_mock:
        with pytest.raises(GradebookCanvasError) as exc_info:
            client._api_request("GET", "courses/1")

    assert exc_info.value.status_code == 403
    sleep_mock.assert_not_called()
    client._api_session.request.assert_called_once()   # no retries


def test_rate_limit_403_is_retried_then_succeeds():
    """A rate-limit 403 is retried after a backoff sleep and the next success is returned."""
    client = _make_client()
    client._api_session = MagicMock()
    client._api_session.request.side_effect = [
        _mock_response(403, text="Rate Limit Exceeded"),
        _mock_response(200, json_data={"ok": True}),
    ]

    with patch("time.sleep") as sleep_mock:
        resp = client._api_request("GET", "courses/1")

    assert resp.json() == {"ok": True}
    assert client._api_session.request.call_count == 2
    sleep_mock.assert_called_once()


# ── pasted cookie normalisation / CSRF decoding ─────────────────────────────

def _csrf_header_sent(csrf_input):
    """Build a client from a pasted CSRF value and return the X-CSRF-Token header post_web actually sends."""
    client = _make_client(session_cookie="sess", csrf_token=csrf_input)
    with patch.object(client._session, "post", return_value=_mock_response(200, json_data={})) as post:
        client.post_web("/courses/1/gradebook_csv")
    return post.call_args.kwargs["headers"]["X-CSRF-Token"]


def test_encoded_csrf_cookie_value_is_decoded_for_the_header():
    """A percent-encoded CSRF cookie value is decoded before going in the header."""
    # What DevTools shows for the _csrf_token cookie is percent-encoded.
    assert _csrf_header_sent("AbC%2Fdef%2Bghi%3D%3D") == "AbC/def+ghi=="


def test_already_decoded_csrf_token_is_left_alone():
    """An already-decoded CSRF token is sent unchanged."""
    assert _csrf_header_sent("AbC/def+ghi==") == "AbC/def+ghi=="


def test_pasted_cookie_noise_is_stripped():
    """Whitespace, quotes, a name= prefix and trailing ; are stripped from pasted cookie values."""
    assert _csrf_header_sent('  _csrf_token=AbC%2Fdef%3D;  ') == "AbC/def="
    client = _make_client(session_cookie=' "canvas_session=abc.def" ; ', csrf_token="x")
    assert client._session.cookies.get("canvas_session") == "abc.def"


def test_csrf_cookie_is_also_sent_encoded_like_a_browser():
    """The _csrf_token cookie itself is stored percent-encoded, as a browser would send it."""
    client = _make_client(session_cookie="sess", csrf_token="AbC%2Fdef%3D")
    assert client._session.cookies.get("_csrf_token") == "AbC%2Fdef%3D"


# ── MFA message / session preflight ─────────────────────────────────────────

def test_mfa_required_403_gets_an_actionable_message():
    """An MFA-required 403 is reworded to say what to configure (CANVAS_ADMIN_TOTP_SECRET)."""
    resp = _mock_response(403, json_data={"errors": "Multi-factor authentication is required. Please reload the page."})
    with pytest.raises(GradebookCanvasError) as exc_info:
        CanvasClient._raise_for_status(resp)
    assert "has not completed multi-factor" in str(exc_info.value)
    assert "CANVAS_ADMIN_TOTP_SECRET" in str(exc_info.value)


def test_verify_web_session_raises_when_canvas_rejects_the_session():
    """verify_web_session raises on a rejected session and succeeds using the cookie session only (no Bearer token)."""
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    bad = _mock_response(403, json_data={"errors": "Multi-factor authentication is required."})
    with patch.object(client._session, "get", return_value=bad):
        with pytest.raises(GradebookCanvasError):
            client.verify_web_session()
    good = _mock_response(200, json_data={"id": 1})
    with patch.object(client._session, "get", return_value=good) as get:
        client.verify_web_session()
    assert "Authorization" not in (get.call_args.kwargs.get("headers") or {})   # session only, no Bearer


# ── API calls: token-only, with cookie-session fallback on an MFA challenge ──

def test_api_calls_do_not_carry_the_browser_cookies():
    """API calls use a separate cookie-free session so the token alone authenticates them."""
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    assert client._api_session is not client._session
    assert client._api_session.cookies.get("canvas_session") is None
    assert client._session.cookies.get("canvas_session") == "sess"


def test_mfa_refusal_on_token_call_retries_with_the_cookie_session():
    """An MFA refusal on a token call is retried once with the logged-in cookie session, without the Bearer header."""
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    client._api_session = MagicMock()
    client._api_session.request.return_value = _mock_response(
        403, text='{"message":"Verification required. Please complete multi-factor authentication"}',
    )
    client._session = MagicMock()
    client._session.cookies.get.return_value = "sess"
    client._session.request.return_value = _mock_response(200, json_data=[{"id": 1}])

    resp = client._api_request("GET", "accounts/1/courses")

    assert resp.json() == [{"id": 1}]
    client._api_session.request.assert_called_once()
    sent_headers = client._session.request.call_args.kwargs["headers"]
    assert "Authorization" not in sent_headers          # cookie session only, no Bearer


def test_mfa_refusal_without_a_web_session_raises_the_actionable_error():
    """With no cookie session to fall back on, an MFA refusal raises the actionable error."""
    client = _make_client()          # no cookies at all
    client._api_session = MagicMock()
    client._api_session.request.return_value = _mock_response(
        403, text='{"message":"Verification required. Please complete multi-factor authentication"}',
    )
    with pytest.raises(GradebookCanvasError) as exc_info:
        client._api_request("GET", "accounts/1/courses")
    assert "has not completed multi-factor" in str(exc_info.value)


def test_mfa_refusal_on_the_cookie_session_too_raises_instead_of_looping():
    """If the cookie-session retry is also refused for MFA, the client raises rather than retrying forever."""
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    mfa = _mock_response(403, text="Multi-factor authentication is required")
    client._api_session = MagicMock()
    client._api_session.request.return_value = mfa
    client._session = MagicMock()
    client._session.cookies.get.return_value = "sess"
    client._session.request.return_value = mfa

    with pytest.raises(GradebookCanvasError):
        client._api_request("GET", "accounts/1/courses")
    client._session.request.assert_called_once()


# ── paginate ────────────────────────────────────────────────────────────────

def _link(url):
    """Build a Canvas-style Link header pointing at *url* as the next page."""
    return {"Link": f'<{url}>; rel="next", <https://x/last>; rel="last"'}


def _paging_client(responses):
    """A client whose API session returns *responses* in order, for paginate tests."""
    client = _make_client()
    client._api_session = MagicMock()
    client._api_session.request.side_effect = responses
    return client


def test_paginate_yields_items_from_every_page():
    """Items from all pages are yielded in order, stopping when there's no next link."""
    client = _paging_client([
        _mock_response(json_data=[{"id": 1}, {"id": 2}],
                       headers=_link("https://test.instructure.com/api/v1/accounts/1/courses?page=2&per_page=100")),
        _mock_response(json_data=[{"id": 3}]),
    ])
    assert [c["id"] for c in client.paginate("accounts/1/courses")] == [1, 2, 3]


def test_paginate_reissues_the_callers_filters_on_numbered_pages():
    """
    Regression: Canvas's Link.next on later /accounts/:id/courses pages can drop
    enrollment_term_id/state[] and reset per_page. Page 2 must be requested with
    the original filters plus page=2, not by following the link verbatim.
    """
    broken_next = "https://test.instructure.com/api/v1/accounts/1/courses?page=2&per_page=10"
    client = _paging_client([
        _mock_response(json_data=[{"id": 1}], headers=_link(broken_next)),
        _mock_response(json_data=[{"id": 2}]),
    ])

    list(client.paginate("accounts/1/courses", enrollment_term_id=118, **{"state[]": ["available"]}))

    second = client._api_session.request.call_args_list[1]
    assert second.args[1] == "https://test.instructure.com/api/v1/accounts/1/courses"
    assert second.kwargs["params"] == {
        "enrollment_term_id": 118, "state[]": ["available"], "per_page": 100, "page": "2",
    }


def test_paginate_follows_bookmark_links_verbatim():
    """Bookmark-style pagination (page=bookmark:...) can't be re-numbered, so its next URL is followed as-is."""
    bookmark = "https://test.instructure.com/api/v1/accounts/1/courses?page=bookmark:abc&per_page=100"
    client = _paging_client([
        _mock_response(json_data=[{"id": 1}], headers=_link(bookmark)),
        _mock_response(json_data=[{"id": 2}]),
    ])

    assert [c["id"] for c in client.paginate("accounts/1/courses", enrollment_term_id=5)] == [1, 2]
    second = client._api_session.request.call_args_list[1]
    assert second.args[1] == bookmark
    assert second.kwargs["params"] == {}


def test_paginate_wraps_a_single_object_response_in_a_list():
    """An endpoint that returns one object (not a list) yields that object once."""
    client = _paging_client([_mock_response(json_data={"id": 9})])
    assert list(client.paginate("courses/9")) == [{"id": 9}]


def test_paginate_empty_first_page_yields_nothing():
    """A term with no courses yields an empty iteration, not an error."""
    client = _paging_client([_mock_response(json_data=[])])
    assert list(client.paginate("accounts/1/courses")) == []


# ── URL building / error messages ────────────────────────────────────────────

@pytest.mark.parametrize("path, expected", [
    ("courses/1", "https://test.instructure.com/api/v1/courses/1"),
    ("/courses/1", "https://test.instructure.com/api/v1/courses/1"),
    ("/api/v1/courses/1", "https://test.instructure.com/api/v1/courses/1"),
    ("https://elsewhere/x", "https://elsewhere/x"),
])
def test_api_url_prefixes_api_v1_once(path, expected):
    """Relative paths get /api/v1 exactly once; absolute URLs pass through."""
    assert _make_client()._api_url(path) == expected


def test_rate_limit_that_never_clears_gives_up_after_five_attempts():
    """Five rate-limited 403s in a row end in a 403 GradebookCanvasError, not an endless loop."""
    client = _make_client()
    client._api_session = MagicMock()
    client._api_session.request.return_value = _mock_response(403, text="Rate Limit Exceeded")

    with patch("time.sleep"), pytest.raises(GradebookCanvasError) as exc_info:
        client._api_request("GET", "courses/1")
    assert exc_info.value.status_code == 403
    assert client._api_session.request.call_count == 5


def test_401_message_says_the_session_expired():
    """A 401 is explained as an expired / logged-out session."""
    with pytest.raises(GradebookCanvasError, match="not logged in or has expired"):
        CanvasClient._raise_for_status(_mock_response(401, json_data={"errors": "unauthorized"}))


def test_error_message_names_the_refused_request_without_query_string():
    """The error says which method and URL Canvas refused, minus any query string."""
    resp = _mock_response(404, json_data={"errors": "missing"})
    resp.request.method = "GET"
    resp.url = "https://test.instructure.com/api/v1/progress/5?x=1"
    with pytest.raises(GradebookCanvasError) as exc_info:
        CanvasClient._raise_for_status(resp)
    assert "[GET https://test.instructure.com/api/v1/progress/5]" in str(exc_info.value)


def test_error_message_falls_back_to_body_text_when_not_json():
    """A non-JSON error page still produces an error carrying its text."""
    resp = _mock_response(502, text="Bad Gateway")
    resp.json.side_effect = ValueError("not json")
    with pytest.raises(GradebookCanvasError, match="Bad Gateway") as exc_info:
        CanvasClient._raise_for_status(resp)
    assert exc_info.value.status_code == 502


# ── web-session calls ────────────────────────────────────────────────────────

def test_post_web_returns_parsed_json_and_posts_to_the_web_root():
    """post_web hits <base>/<path> (no /api/v1) and returns Canvas's JSON envelope."""
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    envelope = {"attachment_id": 1, "progress_id": 2, "filename": "g.csv"}
    with patch.object(client._session, "post", return_value=_mock_response(200, json_data=envelope)) as post:
        assert client.post_web("/courses/7/gradebook_csv") == envelope
    assert post.call_args.args[0] == "https://test.instructure.com/courses/7/gradebook_csv"


def test_post_web_raises_on_a_rejected_request():
    """A 422 from the export endpoint (e.g. bad CSRF token) surfaces as GradebookCanvasError."""
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    bad = _mock_response(422, json_data={"base": "Unexpected error, ID: unknown"})
    with patch.object(client._session, "post", return_value=bad):
        with pytest.raises(GradebookCanvasError) as exc_info:
            client.post_web("courses/7/gradebook_csv")
    assert exc_info.value.status_code == 422


def test_download_web_returns_raw_bytes_following_redirects():
    """download_web fetches via the cookie session, follows redirects, and returns the body bytes."""
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    ok = _mock_response(200)
    ok.content = b"student,grade\n"
    with patch.object(client._session, "get", return_value=ok) as get:
        assert client.download_web("files/9/download?download_frd=1") == b"student,grade\n"
    assert get.call_args.args[0] == "https://test.instructure.com/files/9/download?download_frd=1"
    assert get.call_args.kwargs["allow_redirects"] is True


def test_download_web_raises_on_error():
    """A failed CSV download (e.g. 404 for a vanished attachment) raises GradebookCanvasError."""
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    with patch.object(client._session, "get", return_value=_mock_response(404, text="gone")):
        with pytest.raises(GradebookCanvasError):
            client.download_web("files/9/download")


def test_blank_pasted_values_mean_no_web_session():
    """Whitespace-only or name-only cookie values are treated as absent."""
    client = _make_client(session_cookie="   ", csrf_token="_csrf_token=")
    assert client.has_web_session is False


def test_file_host_canvas_session_cookie_does_not_break_web_session():
    """A second canvas_session cookie from Canvas's file host doesn't hide the main session."""
    # The CSV download redirects to Canvas's file host, which sets its own
    # canvas_session; the next export request must still see the session.
    client = _make_client(session_cookie="sess", csrf_token="csrf")
    client._session.cookies.set(
        "canvas_session", "filehost", domain="a1.cluster1.canvas-user-content.com",
    )
    assert client.has_web_session
