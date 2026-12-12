"""Drawing the QR code and the ticket PDF."""

import io

import segno
from fpdf import FPDF

from venue_ticketing.booking.models import Order
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.core.timeutils import to_tenant_time

from .models import Ticket


def qr_svg(token: str) -> bytes:
    """The QR code for a token, as SVG.

    Args:
        token: The ticket token to encode.

    Returns:
        The SVG image bytes.
    """
    buffer = io.BytesIO()
    segno.make(token, error="m").save(buffer, kind="svg", scale=6, border=2)
    return buffer.getvalue()


def _qr_png(token: str) -> io.BytesIO:
    """Draw a QR code as a PNG image in memory.

    Args:
        token: The ticket token to encode.

    Returns:
        A buffer holding the PNG image.
    """
    buffer = io.BytesIO()
    segno.make(token, error="m").save(buffer, kind="png", scale=8, border=2)
    buffer.seek(0)
    return buffer


def _ascii(text: str) -> str:
    """The built-in PDF fonts only draw basic characters; others become a question mark.

    Args:
        text: The text to print on the ticket.

    Returns:
        The text with other characters replaced.
    """
    return text.encode("latin-1", "replace").decode("latin-1")


def order_pdf(order: Order) -> bytes:
    """One PDF with one page per ticket. The QR code is the same token shown on screen.

    Args:
        order: The paid order whose tickets are printed.

    Returns:
        The PDF file bytes.
    """
    settings = TenantSettings.load()
    occurrence = order.occurrence
    starts = to_tenant_time(occurrence.starts_at, settings.time_zone)
    pdf = FPDF(format=(148, 210))
    pdf.set_auto_page_break(False)
    tickets = Ticket.objects.filter(order_item__order=order).select_related("order_item")
    for ticket in tickets.order_by("seat_key"):
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 20)
        pdf.cell(0, 12, _ascii(occurrence.event.name), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 12)
        pdf.cell(0, 8, _ascii(f"{starts:%d %b %Y, %H:%M}"), new_x="LMARGIN", new_y="NEXT")
        pdf.cell(
            0,
            8,
            _ascii(f"{occurrence.room.location.name} / {occurrence.room.name}"),
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.cell(
            0,
            8,
            _ascii(f"Seat {ticket.seat_key}  -  {ticket.order_item.tier_name}"),
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.cell(0, 8, _ascii(f"Order {order.reference}"), new_x="LMARGIN", new_y="NEXT")
        pdf.image(_qr_png(ticket.token), x=30, y=70, w=88)
        pdf.set_font("Helvetica", "", 8)
        pdf.set_y(165)
        pdf.cell(0, 6, _ascii(settings.tenant_name), align="C")
    return bytes(pdf.output())
