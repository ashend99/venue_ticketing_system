# Tenant demo and test script

Follow this top to bottom, the way you would demo to a tenant. Every flow has three parts:

* **Do**: what you click or type in the screens.
* **Expect**: what you should see on screen.
* **Check the backend**: how to confirm the system behind it did the right thing.

Tick the box when a flow passes. Write down anything that looks wrong. This is a local check as a
**tenant**, not as the central admin.

## 0. Before you start

You need three things running: PostgreSQL, the backend (port 8000) and the frontend (port 5173).
Use Git Bash for every command below.

```bash
cd "/d/Helalien/Venue ticketing system/venue_ticketing_system"
source sourceme.sh
cd "/d/Helalien/Venue ticketing system/venue_ticketing_system"
```

**Open these**

| What | Address |
|---|---|
| Staff panel | http://localhost:5173 |
| Buyer event page | http://localhost:5173/events/EVENT-ID (the ID is in the address after you create an event, or from the API list below) |
| Scanner page | http://localhost:5173/scan |
| Find my tickets | http://localhost:5173/my-tickets |
| Backend alive | http://localhost:8000/health/live and http://localhost:8000/health/ready |
| Public events list (API) | http://localhost:8000/api/v1/events |

**Emails** print in the backend terminal (the one running `runserver`). Look there for tickets,
cancel codes and links.

**Background jobs do not run locally** (no scheduler). Two things depend on them, so run them by hand
when a step says "run the jobs":

```bash
uv run python manage.py shell -c "from venue_ticketing.events.services import publish_pending; print(publish_pending())"
uv run python manage.py shell -c "from venue_ticketing.booking.tasks import expire; print(expire())"
```

The first sends the ticket email after a payment. The second expires old holds and unpaid orders.

**Peek at the database** when a step says "check the backend":

```bash
uv run python manage.py shell
```

then paste the lines the step gives you (`exit()` to leave).

### Known gaps you will meet

* **No screen yet for price templates or for giving each section a price.** Step 4 uses a short
  shell snippet for these. Everything else in the flows is done in the screens.
* **Payments and email setup** (real provider, sender address) is "comes later" in the checklist. The
  fake payment page stands in for the provider.
* **The seat picker is a plain seat list**, not the 3D view.
* **Camera scanning** works on `localhost` with a laptop webcam. A phone needs HTTPS, so use manual
  admission or the laptop for the scan step.

## 1. Sign in and the menu

**Do:** Open the staff panel and sign in as the owner (password only; the authenticator step is off in
local development). Look at the left menu. Sign out and sign in again.

**Expect**
- [ ] Wrong password gives one general error and does not say which part was wrong.
- [ ] The owner sees Overview, Setup, Events, Layouts, Orders, Box office, Reservations, Printed
      tickets, Scanners, Reports, Approvals, and Staff and permissions. No central entries.
- [ ] Five wrong passwords lock the account for a while.

**Check the backend:** `http://localhost:8000/api/v1/auth/me` while signed in shows your role and
every permission.

## 2. Setup (organisation)

**Do:** Setup. Work down the form:
1. **Organisation:** name, support email, **Time zone** and **Currency** (both drop-downs; picking a
   currency fills in its symbol, which you can edit), symbol position.
2. **Terms and cancelling:** write the terms. Tick **Let buyers cancel online**, press **Add window**
   and set, for example, 72 hours / 100% and 24 hours / 50%.
3. **Staff and entry:** hold minutes, most seats, minutes before the start that entry opens, printed
   ticket size.
4. **Daily report email:** tick **Send the daily report**, set the hour, list one email address per
   line. Press **Save**.

**Expect**
- [ ] "Saved." appears, and the checklist ticks "Organisation".
- [ ] A bad address in the report list is refused and the message names the address.
- [ ] Turning the report on with no address is refused.
- [ ] A number box refuses text; the hour only allows 0 to 23.
- [ ] Saving again without changes writes no new audit entry.
- [ ] "Payments and email" shows as coming later and does not block anything.
- [ ] The words on screen are generic (no venue or stadium wording).

**How the terms work:** buyers see your terms (and the cancellation windows) on the checkout page
before paying and must tick "I accept the terms". Each order stores the terms version it accepted;
changing the words raises the version. The words themselves refund nothing: online cancelling and its
refund percentages follow the windows. With cancelling off, buyers are told to contact support.

**How the daily report works:** each day after the chosen hour (tenant time zone) one email with the
previous day's sales, refunds, net, busiest showings and how full the next ones are goes to the listed
addresses. It is sent once per day. Locally it only sends when you run the jobs (step 16).

**Check the backend:** the audit log (`/api/v1/admin/audit`) has a "settings changed" entry. Public
terms: `http://localhost:8000/api/v1/display-settings` shows `terms_text`, `terms_version` and the
cancellation windows.

## 3. Rooms and layouts

**Do:** Layouts. Add your first room (place name, room name). Add a layout named `Demo layout`. Open
`docs/demo-seats.json`, copy everything, paste it into the seat list box of the layout, and press
**Save seat list**. Then **Accept layout**. Try **Copy** once.

**Expect**
- [ ] The layout shows "24 seats", then "accepted".
- [ ] Pasting broken text gives "The seat list is not valid JSON."
- [ ] The setup checklist ticks "Rooms and layouts".
- [ ] Copy creates a second layout; an accepted layout in use is locked, and editing it makes a copy.

**Check the backend:**
```python
from venue_ticketing.venues.models import Layout, Seat

Layout.objects.values_list("name", "accepted_at")
Seat.objects.count()
```

## 4. Prices, then an event

Prices need a small helper step because there is no screen for templates or section prices yet.

**Do (price templates, once):** paste in the shell:
```python
from venue_ticketing.catalog import services

services.add_tier(None, None, "Premium", 8000)  # 80.00
services.add_tier(None, None, "Standard", 5000)  # 50.00
```

**Do (event):** Events, name `Demo Concert`, pick the layout, **Create event**. Add a third price
with **Add price** (for example `Student`, 30.00).

**Do (section prices, once per event):** in the shell:
```python
from venue_ticketing.catalog import services
from venue_ticketing.catalog.models import Event
from venue_ticketing.venues.models import Layout

event = Event.objects.get(name="Demo Concert")
layout = Layout.objects.get(name="Demo layout")
tiers = {t.name: t for t in event.tiers.all()}
services.assign_sections(None, event, layout, {"A": tiers["Premium"], "B": tiers["Standard"]})
```

**Expect**
- [ ] The event lists Premium, Standard and Student with correct amounts.
- [ ] A duplicate price name or a negative amount is refused.
- [ ] The setup checklist ticks "Price templates".

## 5. Showings (dates)

**Do:** In the event, **Add date** with a start in the next days, sales opening now and closing at the
start. Look for warnings under the date. **Publish**. Try **Pause sales** and **Resume sales**.

**Expect**
- [ ] A draft date shows warnings until it is complete (for example a missing price).
- [ ] After publishing the status reads "on sale". Pause shows paused. Resume restores it.
- [ ] A second date in the same room at the same time shows "The room is already used".
- [ ] Publishing twice does not create seats twice.

**Check the backend:**
```python
from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat

o = Occurrence.objects.latest("created_at")
o.status, OccurrenceSeat.objects.filter(occurrence=o).count()  # published, 24
```

## 6. Go live

**Do:** Setup, press **Go live**.

**Expect**
- [ ] If a required step is open you see "Still to do: …". Otherwise "You are live."

## 7. Buyer books seats (the main flow)

**Do:** In a private window open the buyer event page (use `/api/v1/events` to find the ID). Choose
the date, pick 2 seats, **Hold 2 seats**, enter an email, tick the terms, **Continue to payment**.
On the fake payment page press **Pay**. You land on the order page.

**Expect**
- [ ] The picked seats show as held with a countdown, and the total matches the prices.
- [ ] After payment the order page shows the tickets with QR codes and a PDF link.
- [ ] Opening the buyer page in a second window shows those seats as unavailable.
- [ ] Pressing **Fail** on the payment page leaves the order unpaid and the seats return later.
- [ ] Waiting past the hold time (default 10 minutes) frees the seats. Speed this up by running the
      expire job (step 0).

**Check the backend**
```python
from venue_ticketing.booking.models import Order

o = Order.objects.latest("created_at")
o.status, o.total_minor, o.items.count()  # paid, 16000, 2
from venue_ticketing.tickets.models import Ticket

Ticket.objects.filter(order_item__order=o).values_list("status", flat=True)  # two valid tickets
```
- [ ] **Double booking:** try to hold the same seat in two windows at the same moment. Exactly one wins.

## 8. Ticket email and Find my tickets

**Do:** Run the jobs (publish step in section 0). Look in the backend terminal for the email. Then
open **Find my tickets**, enter the buyer email and press **Email me a link**.

**Expect**
- [ ] The ticket email with the order link appears in the terminal.
- [ ] The find-my-tickets link appears in the terminal and works once (about 30 minutes).
- [ ] An email with no orders gets the same neutral answer.

## 9. Buyer cancels and gets a refund

**Do:** On the buyer's order page use the cancel option. A code is emailed (terminal). Enter it.

**Expect**
- [ ] The refund shown follows the tenant's cancellation rules.
- [ ] The cancelled seats become available again.
- [ ] A wrong code is refused.

**Check the backend:** the order is cancelled or partly cancelled, a refund record exists, and an
`order.cancelled` event is in the outbox:
```python
from venue_ticketing.events.models import OutboxEvent

OutboxEvent.objects.values_list("type", flat=True).order_by("-created_at")[:5]
```

## 10. Orders (staff)

**Do:** Orders. Find the order by email or reference. Try **Resend**, **Correct the email**, **Change
a seat**, **Cancel tickets**, and **Refund**.

**Expect**
- [ ] As the owner every action works at once.
- [ ] Each change appears in the order's history.
- [ ] A refund shows its status. A failed refund appears under "Refunds that need attention".

**Check the backend:** `/api/v1/admin/audit` lists each change with who did it.

## 11. Box office (desk and phone sales)

**Do:** Box office. Pick the showing, choose seats, then pay by **Cash**, **Card machine**, **Payment
link** and, once, **Free tickets**.

**Expect**
- [ ] Seats are held while you choose ("Seats on hold") and released if you walk away.
- [ ] Cash and card sales are paid at once and show "Sale done".
- [ ] A payment link order stays unpaid until the buyer pays on the link.
- [ ] Free tickets need the permission (the owner has it).

## 12. Reservations

**Do:** Reservations. Reserve some seats for a name with an end date. Then **Convert** it to tickets
and, for another, **Release** it.

**Expect**
- [ ] Reserved seats show as unavailable to buyers.
- [ ] Converting makes a paid order and tickets. Releasing frees the seats.

## 13. Printed tickets

**Do:** Printed tickets. Pick an order and print.

**Expect**
- [ ] A printable sheet (A4, A5 or narrow roll, per Setup) with a QR on each ticket.

## 14. Entry: scanners

**Do:** Scanners, **Pair a scanner** and note the code. Open `/scan` in another window, enter the
code. Scan a ticket QR from the order page or the printed sheet (laptop webcam). Scan the same
ticket again. Then try **Admit by hand** with a reason.

**Expect**
- [ ] First scan: green "accepted" with seat and event.
- [ ] Second scan: red, saying when it was used.
- [ ] A ticket for another showing or a bad code is refused with a reason.
- [ ] Manual admission needs a reason and shows in the log.
- [ ] Revoking the scanner stops it from scanning.

**Check the backend:**
```python
from venue_ticketing.tickets.models import ScanLog

ScanLog.objects.values_list("result", "reason").order_by("-created_at")[:5]
```

## 15. Cancel or postpone a showing

**Do:** In the event, use the showing actions to **Postpone** (choose "Keep tickets and seats" or
"Keep tickets, offer refunds") and, on another showing, **Cancel**.

**Expect**
- [ ] A postponed showing shows its new date to buyers.
- [ ] A cancelled showing refunds every order and frees nothing for sale.
- [ ] Notice emails appear in the terminal (run the jobs).

## 16. Reports and the daily email

**Do:** Overview, then Reports. Check the totals against what you sold. Change the grouping (day,
showing, channel, price tier). Request an export, then download it. In Setup turn **Daily report
email** On, put your email in the recipients box and set the hour to 0.

**Expect**
- [ ] Sold, income, refunds and net match the orders from steps 7 to 15.
- [ ] Desk takings split cash and card by staff member.
- [ ] The CSV downloads and opens cleanly.
- [ ] Box office role would see seats but no income (check in step 17).

**Check the backend:**
```bash
uv run python manage.py shell -c "from venue_ticketing.reports.tasks import build_summaries, send_daily_email; print(build_summaries(), send_daily_email())"
```
The report email appears in the terminal, and running it again sends nothing (once per day).

## 17. Staff, roles and approvals

**Do:** Staff and permissions. Invite a **Manager** and a **Box office** user (the invitation prints in
the terminal). Sign in as each in a private window. As the manager try a **Refund** (needs approval),
then sign in as the owner and decide it in **Approvals**. Change a permission in the role table.

**Expect**
- [ ] Box office sees no Setup, Events, Reports income or Staff.
- [ ] The manager's refund creates an approval request; after the owner approves, the manager can
      finish it.
- [ ] The owner cannot remove their own ability to manage staff.
- [ ] Switching a person off stops them signing in.

## 18. Events feed (backend only)

The system records business events for the central admin. No central admin runs in this check, so
only confirm they are written:
```python
from venue_ticketing.events.models import OutboxEvent

OutboxEvent.objects.values_list("type", flat=True).distinct()
```
**Expect** `order.paid`, `order.cancelled`, `order.refunded`, `occurrence.published` and
`ticket.scanned` among them.

## 19. Automated checks

```bash
uv run pytest
cd frontend && npm test
```
**Expect:** every test passes (736 backend, 134 frontend at last run).

## Result sheet

| Flow | Pass | Notes |
|---|---|---|
| 1 Sign in | | |
| 2 Setup | | |
| 3 Layouts | | |
| 4 Prices and event | | |
| 5 Showings | | |
| 6 Go live | | |
| 7 Buyer booking | | |
| 8 Emails and find my tickets | | |
| 9 Buyer cancel | | |
| 10 Orders | | |
| 11 Box office | | |
| 12 Reservations | | |
| 13 Printed tickets | | |
| 14 Scanners | | |
| 15 Cancel/postpone | | |
| 16 Reports and email | | |
| 17 Staff and approvals | | |
| 18 Events feed | | |
| 19 Automated tests | | |
