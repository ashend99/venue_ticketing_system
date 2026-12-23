"""Sign-in rules, kept apart from the web layer so they are easy to test."""

from datetime import datetime

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

from .models import User

# A real hash to compare against when the email is unknown, so that response time does not
# reveal whether an account exists.
_DUMMY_HASH = make_password("not-a-real-password")


class InvalidCredentials(Exception):  # noqa: N818 - reads better as a domain term
    """The sign-in was refused. ``code`` says why, so the screen can tell the person.

    Codes: ``unknown_email``, ``wrong_password``, ``locked`` and ``inactive``.
    """

    def __init__(
        self,
        code: str,
        detail: str,
        *,
        retry_after_seconds: int | None = None,
        attempts_left: int | None = None,
    ) -> None:
        """Create the error.

        Args:
            code: Short machine-readable reason.
            detail: Plain-language message for the person signing in.
            retry_after_seconds: For a locked account, how long until it opens again.
            attempts_left: For a wrong password, how many tries remain before the lock.
        """
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.retry_after_seconds = retry_after_seconds
        self.attempts_left = attempts_left


def _minutes_text(seconds: int) -> str:
    """Say a waiting time in plain words, rounding up to whole minutes.

    Args:
        seconds: Time left, in seconds.

    Returns:
        For example "1 minute" or "14 minutes".
    """
    minutes = max(1, -(-seconds // 60))
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


def locked_error(user: User, now: datetime) -> InvalidCredentials:
    """Build the error for a locked account, saying how long is left.

    Args:
        user: The locked user.
        now: The current time.

    Returns:
        The error to raise or to turn into a response.
    """
    until = user.locked_until or now
    left = max(1, int((until - now).total_seconds()))
    return InvalidCredentials(
        "locked",
        f"Too many wrong attempts. This account is locked for {_minutes_text(left)}.",
        retry_after_seconds=left,
    )


def authenticate_password(email: str, password: str, now: datetime | None = None) -> User:
    """Check an email and password and return the user, or raise ``InvalidCredentials``.

    Failed attempts are counted and lock the account for a while (see ``AUTH_*`` settings).
    The error says which part was wrong, because staff sign in to their own organisation's
    dashboard and a clear message helps them more than it helps a stranger.

    Args:
        email: The email typed at sign-in.
        password: The plain password typed.
        now: The current time; passed in by tests.

    Returns:
        The signed-in user.
    """
    moment = now or timezone.now()
    user = User.objects.filter(email=email.strip().lower()).first()
    if user is None:
        check_password(password, _DUMMY_HASH)
        raise InvalidCredentials("unknown_email", "No account uses that email address.")
    if not user.is_active:
        check_password(password, _DUMMY_HASH)
        raise InvalidCredentials("inactive", "This account has been switched off.")
    if user.is_locked(moment):
        check_password(password, _DUMMY_HASH)
        raise locked_error(user, moment)
    if not user.check_password(password):
        user.register_failed_login(moment)
        if user.is_locked(moment):
            raise locked_error(user, moment)
        remaining = settings.AUTH_MAX_FAILED_ATTEMPTS - user.failed_login_count
        raise InvalidCredentials(
            "wrong_password",
            f"The password is wrong. {remaining} {'try' if remaining == 1 else 'tries'} left "
            "before the account is locked.",
            attempts_left=remaining,
        )
    user.reset_failed_logins()
    return user
