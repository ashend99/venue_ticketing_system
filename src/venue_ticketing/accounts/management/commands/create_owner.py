"""Create the first owner of a tenant. There is no public sign-up, so this is how it starts."""

import getpass
import os
from typing import Any

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from venue_ticketing.access.catalog import OWNER
from venue_ticketing.access.models import Role
from venue_ticketing.access.services import ensure_builtin_roles
from venue_ticketing.accounts.models import User


class Command(BaseCommand):
    """Create an owner account. The password is read from OWNER_PASSWORD or prompted for."""

    help = "Create the first owner account for this tenant."

    def add_arguments(self, parser: CommandParser) -> None:
        """Define the command's options.

        Args:
            parser: The argument parser to add the options to.
        """
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", default="")

    def handle(self, *args: Any, **options: Any) -> None:
        """Create the owner.

        Args:
            args: Unused positional arguments.
            options: The parsed command-line options.
        """
        ensure_builtin_roles()
        email = options["email"].strip().lower()
        if User.objects.filter(email=email).exists():
            raise CommandError(f"{email} already exists.")
        password = os.environ.get("OWNER_PASSWORD") or getpass.getpass("Password: ")
        try:
            validate_password(password)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        User.objects.create_user(email, password, Role.objects.get(key=OWNER), name=options["name"])
        self.stdout.write(self.style.SUCCESS(f"Owner {email} created."))
