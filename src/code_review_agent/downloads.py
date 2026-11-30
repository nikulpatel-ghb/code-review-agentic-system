
"""Short-lived, unguessable download URLs for per-session Excel reports."""
from __future__ import annotations

from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from starlette.responses import Response
from starlette.routing import Route

_LOCK = Lock()
_REPORTS: dict[str, tuple[float, bytes, str]] = {}
_TTL = 3600


def register_report(content: bytes, review_id: str, previous: str = "") -> str:
    token = token_urlsafe(32)
    now = monotonic()
    with _LOCK:
        for key in list(_REPORTS):
            if _REPORTS[key][0] < now - _TTL or (previous and previous.endswith(key)):
                del _REPORTS[key]
        _REPORTS[token] = (now, content, f"review-{review_id}.xlsx")
    return f"./api/reports/{token}"


async def download_report(request):
    with _LOCK:
        report = _REPORTS.get(request.path_params["token"])
    if report is None or report[0] < monotonic() - _TTL:
        return Response("This report download has expired. Run the review again.", status_code=404)
    _, content, filename = report
    return Response(
        content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


REPORT_ROUTES = [Route("/api/reports/{token}", download_report, methods=["GET"])]

