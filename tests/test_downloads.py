import asyncio

from starlette.requests import Request

from code_review_agent import downloads


def response_for(url):
    request = Request({"type": "http", "path_params": {"token": url.rsplit("/", 1)[-1]}})
    return asyncio.run(downloads.download_report(request))


def test_download_content_headers_and_token_isolation():
    first = downloads.register_report(b"first workbook", "one")
    second = downloads.register_report(b"second workbook", "two")
    assert first != second
    response = response_for(first)
    assert response.status_code == 200
    assert response.body == b"first workbook"
    assert response.headers["cache-control"] == "private, no-store"
    assert 'review-one.xlsx' in response.headers["content-disposition"]
    assert response_for(second).body == b"second workbook"
    replacement = downloads.register_report(b"updated", "one", first)
    assert response_for(first).status_code == 404
    assert response_for(replacement).body == b"updated"


def test_expired_download(monkeypatch):
    url = downloads.register_report(b"workbook", "expired")
    now = downloads.monotonic()
    monkeypatch.setattr(downloads, "monotonic", lambda: now + downloads._TTL + 1)
    assert response_for(url).status_code == 404
