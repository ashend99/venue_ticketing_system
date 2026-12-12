"""Describes the scanner device header in the API schema."""

from typing import Any

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class DeviceAuthenticationScheme(OpenApiAuthenticationExtension):
    """The scanner's ``Authorization: Device <token>`` header."""

    target_class = "venue_ticketing.tickets.views.DeviceAuthentication"
    name = "deviceToken"

    def get_security_definition(self, auto_schema: Any) -> dict[str, Any]:
        """Describe the header as an API key.

        Args:
            auto_schema: The schema generator for the view.

        Returns:
            The OpenAPI security scheme.
        """
        return {"type": "apiKey", "in": "header", "name": "Authorization"}
