"""Sign-in rules, kept apart from the web layer so they are easy to test."""

from datetime import datetime

from django.contrib.auth.hashers import check_password, make_password

from .models import User

# A real hash to compare against when the email is unknown, so that response time does not
# reveal whether an account exists.
_DUMMY_HASH = make_password("not-a-real-password")


class InvalidCredentials(Exception):  # noqa: N818 - reads better as a domain term
    """The email or password is wrong, or the account is inactive or locked.

    One error covers all of these so the response never reveals which one applied.
    """


def authenticate_password(email: str, password: str, now: datetime | None = None) -> User:
    """Check an email and password and return the user, or raise ``InvalidCredentials``.

    Failed attempts are counted and lock the account for a while (see ``AUTH_*`` settings).

    Args:
        email: The email typed at sign-in.
        password: The plain password typed.
        now: The current time; passed in by tests.

    Returns:
        The signed-in user.
    """
    user = User.objects.filter(email=email.strip().lower()).first()
    if user is None:
        check_password(password, _DUMMY_HASH)
        raise InvalidCredentials
    if not user.is_active or user.is_locked(now):
        check_password(password, _DUMMY_HASH)
        raise InvalidCredentials
    if not user.check_password(password):
        user.register_failed_login(now)
        raise InvalidCredentials
    user.reset_failed_logins()
    return user
