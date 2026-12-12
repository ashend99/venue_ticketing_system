"""Turn rule violations from services into clean 400 answers."""

from collections.abc import Callable

from rest_framework import status
from rest_framework.response import Response


def guarded[T](
    action: Callable[[], T], errors: tuple[type[Exception], ...]
) -> tuple[T | None, Response | None]:
    """Run ``action``; if it raises one of ``errors`` return a 400 response with the message.

    Args:
        action: Function to run.
        errors: Exception types to turn into a 400 answer.

    Returns:
        The action's result and no response, or None and a 400 response.
    """
    try:
        return action(), None
    except errors as error:
        return None, Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)


def not_found() -> Response:
    """A plain 404.

    Returns:
        A 404 response.
    """
    return Response(status=status.HTTP_404_NOT_FOUND)
