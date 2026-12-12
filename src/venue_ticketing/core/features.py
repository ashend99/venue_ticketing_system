"""Features the central admin can switch on or off for a tenant."""

DESK_SALES = "desk_sales"
RESERVATIONS = "reservations"
SCANNING = "scanning"
REPORTS = "reports"
EXPORTS = "exports"

# Every feature a package can include. A new feature is added here and nowhere else.
ALL_FEATURES = (DESK_SALES, RESERVATIONS, SCANNING, REPORTS, EXPORTS)


def is_enabled(name: str) -> bool:
    """Whether a feature is on for this tenant. Everything is on until the central admin says so.

    Args:
        name: The feature name.

    Returns:
        True when the feature is enabled.
    """
    from .models import TenantSettings

    enabled = TenantSettings.load().enabled_features
    return enabled is None or name in enabled
