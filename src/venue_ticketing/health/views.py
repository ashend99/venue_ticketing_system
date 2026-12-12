"""Health endpoints used by the sandbox, the pipeline and, later, the central admin."""

from django.http import HttpRequest, JsonResponse

from . import checks


def live(request: HttpRequest) -> JsonResponse:
    """Say the process is running. Never touches other services, so it is always fast.

    Args:
        request: The incoming Django request.

    Returns:
        A JSON response saying the process is alive.
    """
    return JsonResponse({"status": "ok"})


def ready(request: HttpRequest) -> JsonResponse:
    """Say whether the backend can serve traffic: the database and the cache must answer.

    Args:
        request: The incoming Django request.

    Returns:
        A JSON response with the checks; status 503 when one fails.
    """
    results = {"database": checks.check_database(), "cache": checks.check_cache()}
    healthy = all(results.values())
    body = {
        "status": "ok" if healthy else "unavailable",
        "checks": {name: "ok" if passed else "failed" for name, passed in results.items()},
    }
    return JsonResponse(body, status=200 if healthy else 503)
