# Tenant demo, test and learning guide

Follow this top to bottom, the way you would demo to a tenant. It also teaches you the code: every
flow shows the **screen**, the **file behind the screen**, the **API call**, the **backend code that
answers it** and the **database tables it touches**. Test and learn at the same time.

Every flow has these parts:

* **Do**: what you click or type.
* **Expect**: what you should see. Tick the box when it passes.
* **Behind the scenes**: the chain *screen file → API call → view → service → tables*.
* **Check the backend**: how to confirm the database and logs agree with the screen.
* **Read the code**: where to read to understand this flow.

This is a local check as a **tenant**, not as the central admin.

---

## Part A. How the code is organised

### A1. The big picture

```
Browser (React)  --HTTP /api/v1/...-->  Django + DRF  -->  PostgreSQL
 frontend/src                            src/venue_ticketing
                                              |
                                              +--> outbox table --> background jobs (Celery)
                                                                      emails, refunds, reports,
                                                                      pushes events to central admin
```

* **One codebase, two modes.** A tenant deployment and the central admin run the same code.
  `CENTRAL_ADMIN_ENABLED=true` turns on the `central` app and its menus. Locally you are a tenant.
* **Staff panel** = the React app behind sign-in (the menu). **Buyer pages** are public React pages:
  `/events/<id>`, `/orders/<id>`, `/my-tickets`, `/pay/fake/<id>`. **Scanner page** = `/scan`.
* Vite (port 5173) serves the React app and forwards `/api` and `/health` to Django (port 8000), so
  the browser sees one address and cookies just work.

### A2. Frontend map (`frontend/src`)

| File | What it is |
|---|---|
| `main.tsx`, `App.tsx` | Start-up. `App` looks at the address and picks: buyer page, scanner, my-tickets, fake pay, or the staff panel (sign-in gate). |
| `AuthContext.tsx` | Holds the signed-in user and `modeFor(action)` (allowed / needs approval / not allowed). Every screen uses it to hide or disable things. |
| `Shell.tsx` | The signed-in frame: the grouped menu and the current screen. The menu only lists items the role may use. |
| `router.ts` | Tiny router. The address after `#` is the screen: `#/events/<id>`. This is what makes the browser Back button work. |
| `ui.tsx` | Shared pieces: `BackLink`, `PageHeader`, `Panel`, `Badge`, `Notices`. |
| `api.ts` | The only place that talks to the backend: adds the CSRF header, throws `ApiError` with the server's message. |
| `approvals.ts` | "Ask for approval, wait, then retry" logic used by Orders and showing actions. |
| `types.ts`, `format.ts`, `useDisplaySettings.ts` | Data shapes, date/money formatting, tenant time zone. |
| `screens/*Screen.tsx` | One file per menu item (Setup, Events, Rooms, Orders, ...). |
| `BuyerEventPage.tsx`, `SeatPicker.tsx`, `OrderPage.tsx`, `FakePayPage.tsx`, `MyTicketsPage.tsx`, `CodeConfirm.tsx` | The buyer side. |
| `ScannerPage.tsx` | The phone/laptop scanner. |
| `app.css` | The whole design system (colours at the top, change them there). |
| `*.test.tsx`, `testHelpers.ts` | Frontend tests. `mockApi({"GET /path": ...})` fakes the backend. |

### A3. Backend map (`src/venue_ticketing`)

Each folder is a Django "app". The pattern is the same everywhere:

`urls.py` (address → view) → `views.py` (check permission, read input, call a service, shape the
answer) → `services.py` (the real business rules) → `models.py` (database tables).

| App | Owns | Key tables (models) |
|---|---|---|
| `accounts` | Sign-in, second step (authenticator), invitations, staff | User, TotpDevice, RecoveryCode, Invitation |
| `access` | Roles and what each role may do. `catalog.py` is the master list of actions. `permissions.py` has `has_action("...")` used on views. | Role, RolePermission |
| `approvals` | "Needs approval" requests and decisions | ApprovalRequest |
| `audit` | Append-only log of who did what | AuditEntry |
| `core` | Tenant settings (name, time zone, terms, report email), money, time-zone helpers, feature switches | TenantSettings |
| `tenant_setup` | The Setup screen's checklist, saving settings, Go live | (uses TenantSettings) |
| `venues` | Places, rooms, layouts, seats | Location, Room, Layout, Section, Seat |
| `catalog` | Events, prices, dates (showings), publishing, reservations tables | Event, PriceTier, SectionTier, Occurrence, OccurrenceSeat, OccurrencePrice, Postponement, Reservation |
| `booking` | Holds, orders, desk sales, cancelling, postponing, seat changes | Hold, HoldItem, Order, OrderItem, SeatChange, OrderCode, Contact |
| `payments` | Checkout, payment provider (a fake one locally), refunds | Payment, PaymentEvent, Refund |
| `tickets` | Tickets with signed QR codes, scanner pairing, scanning | Ticket, ScannerDevice, PairingCode, ScanLog |
| `reports` | Daily summaries, reports, exports, daily email | DailySummary, ExportJob |
| `events` | The outbox: business events recorded in the same transaction, then published | OutboxEvent |
| `central` | Central admin only (tenants, packages, releases, health) | Tenant, Package, Release, ... |
| `health`, `observability` | `/health/live`, `/health/ready`, metrics | |
| `settings/` | `base.py` (shared), `dev.py` (local), `prod.py`, `test.py` | |

Tests live in `tests/<app>/`. For example `tests/booking/test_holds.py` proves the double-booking rule.

### A4. Four ideas that explain most of the code

1. **Permissions are per action, not per screen.** `access/catalog.py` lists actions such as
   `order.cancel`. A role gives each action one mode: allowed, needs approval, not allowed. Views are
   protected with `has_action("order.cancel")`; the frontend hides the button with `modeFor(...)`.
2. **Money is whole numbers.** Everything is stored in minor units (cents). `5000` means 50.00. The
   screens convert; `TenantSettings.format_amount` formats.
3. **The outbox.** When something important happens (`order.paid`) the service calls
   `events.services.emit(...)`, which writes an `OutboxEvent` row *in the same database transaction*.
   A job (`publish_pending`) later delivers it to listeners (emails) and to the central admin. If the
   transaction fails, no event exists, so nothing is lost or invented.
4. **Seats cannot be double-sold.** `booking.services.create_hold` locks the seat rows in the database
   (`select_for_update`) and checks `seat_is_free` inside one transaction. Two buyers at once: one waits,
   then sees the seat taken.

### A5. One request, traced end to end

Pressing **Pause sales** on a date:

1. `frontend/src/screens/EventsScreen.tsx` button calls `api('POST', '/admin/occurrences/<id>/pause')`.
2. `api.ts` sends it with the CSRF header and cookie.
3. `src/venue_ticketing/urls.py` sends `/api/v1/admin/` to `catalog/urls.py`, which maps `pause` to
   `PauseView`.
4. `catalog/views.py` `PauseView`: `has_action("event.manage")` passes, then it calls
   `services.set_paused(...)`.
5. `catalog/services.py` `set_paused` changes `Occurrence.status` and writes an audit entry.
6. The view returns the date; the screen reloads the list and shows "Sales paused".

You can watch steps 1 to 6 happen: see the **Network** tab in section 0 and the SQL tip below.

---

## 0. Before you start

You need PostgreSQL, the backend (port 8000) and the frontend (port 5173). Use Git Bash:

```bash
cd "/d/Helalien/Venue ticketing system/venue_ticketing_system"
source sourceme.sh
cd "/d/Helalien/Venue ticketing system/venue_ticketing_system"
uv run python manage.py runserver 8000
```

Frontend, in a second terminal:

```bash
cd "/d/Helalien/Venue ticketing system/venue_ticketing_system/frontend"
npm run dev
```

**Test frontend and backend at the same time: keep three things visible**

1. The staff panel in the browser.
2. **Browser dev tools → Network tab** (F12). Filter "Fetch/XHR". Click any row to see the request,
   the JSON answer and the status code. This shows exactly which API each button calls.
3. The **backend terminal**. It prints every request (`POST /api/v1/... 200`), errors, and **emails**.

Optional fourth: a Django shell to look at tables after each step:

```bash
uv run python manage.py shell
```

**Open these**

| What | Address |
|---|---|
| Staff panel | http://localhost:5173/ (screens are `#/events`, `#/orders/...`; Back works) |
| Buyer website (home) | http://localhost:5173/site (events as cards; `site/HomePage.tsx`) |
| Buyer event page | click a card on the home page, or http://localhost:5173/site/events/EVENT-ID |
| Scanner page | http://localhost:5173/scan |
| Find my tickets | http://localhost:5173/site/my-tickets |
| Backend alive | http://localhost:8000/health/live and /health/ready |
| Public events (API) | http://localhost:8000/api/v1/events |
| Who am I (API) | http://localhost:8000/api/v1/auth/me |

**Background jobs do not run locally** (no scheduler). Run them by hand when a step says "run the jobs":

```bash
uv run python manage.py shell -c "from venue_ticketing.events.services import publish_pending; print(publish_pending())"
uv run python manage.py shell -c "from venue_ticketing.booking.tasks import expire; print(expire())"
```

The first delivers outbox events. The second expires old holds and unpaid
orders. In production Celery Beat runs these on a timer (`settings/base.py`, `CELERY_BEAT_SCHEDULE`).

**Known gaps you will meet**

* "Payments and email" setup is "comes later"; the **fake payment page** stands in for a provider.
* The seat picker is a plain seat list, not a 3D view.
* Camera scanning works on `localhost` with a laptop webcam; a phone needs HTTPS. Use "Admit by hand"
  for phones.

---

## 1. Sign in, the menu and moving around

**Screen:** sign-in page, then the left menu. **Files:** `screens/SignInScreen.tsx`, `AuthContext.tsx`,
`Shell.tsx`, `router.ts`.

**Do**
1. Open the staff panel. Try a wrong password, then the right one (password only; the authenticator
   step is switched off in local development).
2. Look at the menu groups: Home, Manage, Selling, Entry, Insight, Team.
3. Click Events, then Orders, then press the **browser Back button** twice. Refresh the page.
4. Sign out and in again.

**Expect**
- [ ] Wrong password gives one general error that does not say which part was wrong.
- [ ] The owner sees Overview, Setup, Events, Rooms, Orders, Box office, Reservations, Printed
      tickets, Scanners, Reports, Approvals, Staff and permissions. No central entries.
- [ ] The address changes (`#/events`, `#/orders`). Back and Forward move between screens. A refresh
      keeps you on the same screen.
- [ ] Five wrong passwords lock the account for a while.

**Behind the scenes**
`SignInScreen` → `POST /auth/login` → `accounts/views.py` `LoginView` → `accounts/services.py`
`authenticate_password` (checks lock-out, hashes). If `SECOND_STEP_ENABLED` is true it asks for the
authenticator (`accounts/second_step.py`); `settings/dev.py` sets it false. After sign-in `AuthContext`
calls `GET /auth/me`, which returns your role and every action's mode (`UserSerializer.get_permissions`
in `accounts/serializers.py`). `Shell` filters `MENU` by those modes.

**Check the backend**
- Open http://localhost:8000/api/v1/auth/me while signed in: your role and `permissions`.
- Shell: `from venue_ticketing.accounts.models import User; User.objects.values_list("email", "failed_login_count", "locked_until")`
  shows the lock-out counters.

**Read the code:** `accounts/views.py` (LoginView), `accounts/services.py`, `access/catalog.py` (all
actions), `Shell.tsx` (MENU list). Tests: `tests/accounts/test_login_api.py`.

---

## 2. Setup (organisation)

**Screen:** Setup. **File:** `screens/SetupScreen.tsx`.

**Do** Work down the form:
1. **Organisation:** name, support email, **Time zone** and **Currency** (drop-downs; a currency fills
   in its symbol, which you can edit), symbol position.
2. **Terms and cancelling:** write the terms. Tick **Let buyers cancel online**, press **Add window**
   and set, for example, 72 hours / 100% and 24 hours / 50%. **Remove window** removes one.
3. **Staff and entry:** hold minutes, most seats, minutes before the start that entry opens, printed
   ticket size.
4. **Daily report email:** tick **Send the daily report**, pick the time (for example 08:30), list emails separated by commas. **Save** (the message appears at the bottom of the window).

**Expect**
- [ ] "Saved." and the checklist ticks "Organisation".
- [ ] A bad report address is refused and the message names it.
- [ ] Turning the report on with no address is refused.
- [ ] Number boxes refuse text; the time box only takes a real time. Terms: change them twice; "Earlier versions" lists every saved version.
- [ ] Saving again with no change writes no new audit entry.
- [ ] "Payments and email" shows as coming later and does not block.
- [ ] Words on screen are generic (no venue or stadium wording).

**Behind the scenes**
`GET /admin/setup` and `PATCH /admin/setup` → `tenant_setup/views.py` `SetupView` →
`tenant_setup/services.py` `update_settings` (`_coerce` turns text into numbers/booleans,
`_clean_recipients` validates addresses, terms version goes up when the words change) → saved on
`core/models.py` `TenantSettings` (one row; `clean()` rejects "report on, no address") → `audit.record`.
The checklist comes from `checklist(...)`; **Go live** is `go_live` (flow 6). The options for the two
drop-downs come from `core/timeutils.py` `time_zone_options()` and `core/currency.py`.

**How terms work:** buyers see the terms and cancellation windows on checkout
(`SeatPicker.tsx`, from public `GET /display-settings`, `core/serializers.py`) and must tick "I accept
the terms". The order stores the terms version. The words refund nothing: refunds follow the windows
(`booking/flows.py` `site_cancel_quote`). Cancelling off means buyers contact support.

**How the daily report works:** each day after the chosen time (tenant time zone) one email with
yesterday's sales, refunds, net and upcoming showings goes to the list, once per day
(`reports/tasks.py` `send_daily_email`, `reports/emails.py`, table `DailyReportSent`). Locally it runs
only when you run it (flow 16).

**Check the backend**
- http://localhost:8000/api/v1/display-settings shows `terms_text`, `terms_version`, cancellation windows.
- Shell: `from venue_ticketing.core.models import TenantSettings; s = TenantSettings.load(); s.time_zone, s.terms_version, s.daily_report_enabled`
- Audit: http://localhost:8000/api/v1/admin/audit has a "settings changed" entry.

**Read the code:** `tenant_setup/services.py`, `core/models.py`. Tests: `tests/tenant_setup/test_setup.py`,
`frontend/src/Setup.test.tsx`.

---

## 3. Rooms and layouts

**Screens:** Models, then Rooms. **Files:** `screens/ModelsScreen.tsx`, `screens/RoomsScreen.tsx`
(room list, room page, layout page).

A **model** is a 3D room we provide: a folder in `room-models/` holding `model.glb` (the 3D file) and
`seats.json` (sections, seat positions and optionally the camera `view`, which can give
`bounds` that keep the camera inside the room). It must be **registered**
under a name before a room can use it.

A **room** is where events happen (one hall). It takes one of the room models we provide, which fixes
where the seats are. A **layout** is one way of using that room: it starts with every seat, and you
leave out the ones it does not sell.

**Do**
1. Open **Models**. Pick the folder `auditorium`, name it `Auditorium`, **Register model**. (If it is
   already listed, skip this.) Then open **Rooms**: it shows "Add your first room". Name it `Hall 1`,
   keep the model **Auditorium**; the seats are shown below the form. **Add room** opens the room's
   page.
2. Under **Layouts**, add `Full house`. Its page opens with all 150 seats.
3. Switch between **2D map** and **3D view**. In 3D, tap a seat and press **View from seat**.
4. **Save seats**, then **Yes, save**: saving always confirms the seating. The seats lock; **Edit
   seats** unlocks them.
5. Go back to the room and add `Front rows only`. Click the row letters F to J to leave them out,
   then **Save seats**.
6. Change a seat and press **Back**: you are asked whether to leave without saving.
7. In the room's layouts table try **Rename**, **Copy** and **Delete**.

**Expect**
- The layouts table shows `150 of 150` and `75 of 150` seats used.
- Buyers never see left-out seats. A layout that dates already use is copied when you change it.
- A room is renamed with **Edit** on the Rooms list, not inside the room. It can be deleted only when
  it has no layouts.

**Behind the scenes**

| On screen | API (under `/api/v1/admin`) | Backend (`venues/views.py` → `venues/services.py`) |
|---|---|---|
| Rooms list and room page | `GET /venues` | `VenueTreeView`: rooms, their layouts, seat counts, and the room models |
| Models page list | `GET /models` | `ModelListView.get`: registered models, and folders not yet registered |
| Register model | `POST /models` | `ModelListView.post` → `register_model` (checks the folder's files) |
| Rename / Remove model | `PATCH` / `DELETE /models/<id>` | `ModelDetailView` → `rename_model` / `remove_model` (not while a room uses it) |
| Seats of a model (preview) | `GET /models/folders/<folder>` | `ModelPreviewView` → `model_files.read_folder` |
| The 3D file (public) | `GET /api/v1/room-models/<folder>/model.glb` | `model_file` |
| Add room | `POST /rooms` | `RoomCreateView` → `pick_model` (registered models only); goes into one default place |
| Edit room | `PATCH /rooms/<id>` | `RoomDetailView.patch` (the model changes only while there are no layouts) |
| Delete room | `DELETE /rooms/<id>` | `RoomDetailView.delete` → `delete_room` |
| Add layout | `POST /layouts` | `LayoutCreateView` → `create_layout` → `apply_seat_list` (copies the model's seats) |
| Open a layout | `GET /layouts/<id>` | `LayoutDetailView.get`: every seat, with `used` and `out_of_service` |
| Save seats | `PUT /layouts/<id>/unused`, then `POST /layouts/<id>/accept` | `UnusedSeatsView` → `set_unused_seats`; `AcceptLayoutView` → `accept_layout` |
| Rename layout | `PATCH /layouts/<id>` | `LayoutDetailView.patch` |
| Copy layout | `POST /layouts/<id>/copy` | `CopyLayoutView` → `copy_layout` |
| Delete layout | `DELETE /layouts/<id>` | `LayoutDetailView.delete` → `delete_layout` |

All of these need the `layout.manage` action. Buyers use the public `GET /api/v1/layouts/<id>`
(`PublicLayoutView`), which leaves out the seats the layout does not use.

**Tables** (`venues/models.py`): `RoomModel` (name → folder); `Location` → `Room` (`room_model`) → `Layout` (`accepted_at`) →
`Section` and `Seat`. Every layout has its **own copy** of the seats: `seat_key`, row, number, `x y z`,
and `excluded` (left out). `excluded` is a choice of this layout; `service_status` is a broken seat.

**Rules that matter**
- A layout used by a published date is locked (`is_locked`). Changing its seats copies it first
  (`editable_layout`), so sold tickets keep their seats. Saving an unchanged choice copies nothing.
- Publishing a date creates one `OccurrenceSeat` for each seat that is not `excluded`
  (`catalog/services.py` `publish_occurrence`). Selling works on those rows, not on `Seat`.
- A layout that any date or event points at cannot be deleted.
- A new room model needs no code: add its folder to `room-models/` (or the folder set in
  `ROOM_MODELS_DIR`), then register it on the Models page.

**Check the backend**
```python
from venue_ticketing.venues.models import Room

r = Room.objects.get(name="Hall 1")
[(l.name, l.seats.filter(excluded=False).count(), l.accepted_at) for l in r.layouts.all()]
```

**Read the code:** `venues/services.py`, `venues/model_files.py`, `venues/models.py`. Tests:
`tests/venues/`, `frontend/src/Rooms.test.tsx`, `Models.test.tsx`.

---

## 4. Events, prices and dates

**Screen:** Events. **File:** `screens/EventsScreen.tsx` (list `EventList`, one event `EventPage`).

**Default prices** (the list every new event starts with) live at the bottom of the Events list page (`screens/PriceTemplates.tsx`). Add `Adult` 50.00 and `Child` 20.00 there first; new events copy them. Change/Delete there never touches events that exist already.

**Do**
1. **New event** (button, top right; shown when the form is hidden): name `Demo Concert`, choose the
   room and layout → **Create event**. You land on the event's page. Note the address `#/events/<id>`.
2. On the event page: **Prices → Add a price** `Student`, 30.00. Then **Change** it to 35 → **Save price**.
3. **Dates**: a line at the top shows the first and last date and how many showings there are. The
   add boxes are blank and, once there are dates, sit behind **Add more dates**.
   **Add dates**: start in a few days, end 2 hours later → **Add date**. The row shows
   "Sales open …". Try **Change time**, then **Save time** (or **Cancel**). **Show dates** / **Hide
   dates** opens and closes the list; it starts closed when there are more than 5 dates.
**Clear drafts** (beside the list heading) removes every draft date at once, after asking;
   published dates stay.
4. **Add another date**, then **Delete** it (drafts only; a confirm box appears).
5. **Details**: add a description, set **Sales open on** to a later time and **Save details**. Every
   upcoming date shows the new opening, published ones too (buyers see them but cannot book yet).
   Set it back to now afterwards. A time after a date starts is refused.
6. Press **← Back to events**, then open the event again from the table.

7. **Price by section** (panel on the event page): tick one or more prices for each section, for
   example Main = Premium **and** Student (Adult and Child style). The first price in the event's
   price list is the section's default. **Save section prices**.
8. **Dates**: use **One date**, or **Repeat over several days** for continuous shows, then **Publish all**.
   Delete a whole event from the list (confirm box); only events with no published dates can go.
9. Buyer side: on the seat picker, pick a seat in a section with two prices. A **Ticket type for each
   seat** drop-down appears (default = first price). Hold the seats; the total uses each seat's choice.
   The **Box office** screen has the same drop-down.

**Expect**
- [ ] The event page lists Premium, Standard, Student with correct amounts; changed price shows the new amount.
- [ ] A duplicate price name or negative amount is refused with a message.
- [ ] The first event goes through "Back" and "Open" without losing the list.
- [ ] A bad address like `#/events/nonsense` shows "could not be found" and a Back button.
- [ ] A section with two prices shows a drop-down per picked seat; the hold total follows the choices.
- [ ] A price not offered for a seat is refused (`price_invalid`).

**Behind the scenes**

| Button | API | Backend |
|---|---|---|
| Create event | `POST /admin/events` | `catalog/views.py` `EventListView.post` → `services.create_event` (copies the template tiers) |
| Add / change / delete a default price | `POST /admin/price-templates`, `PATCH` / `DELETE /admin/tiers/<id>` | `PriceTemplateView`, `TierDetailView` → `services.add_tier` / `change_tier_price` / `delete_tier` (refused while a section or a published date uses it) |
| Add a price | `POST /admin/events/<id>/tiers` | `TierCreateView` → `services.add_tier` |
| Change a price | `PATCH /admin/tiers/<id>` | `TierDetailView` → `services.change_tier_price` (new seats use the new price; sold ones keep theirs) |
| Add date | `POST /admin/events/<id>/occurrences` | `OccurrenceCreateView` → `services.create_occurrence` (opens at the event's sales opening, clash warnings) |
| Change time | `PATCH /admin/occurrences/<id>` | `OccurrenceDetailView.patch` → `services.reschedule_occurrence` |
| Clear drafts | `DELETE /admin/events/<id>/drafts` | `DraftsView` → `services.delete_drafts` |
| Delete (draft) | `DELETE /admin/occurrences/<id>` | `OccurrenceDetailView.delete` → `services.delete_occurrence` |
| Save details | `PATCH /admin/events/<id>` | `EventDetailView.patch` (description, image; sales opening → `services.set_sales_opening`) |
| Save section prices | `PUT /admin/events/<id>/section-prices` | `SectionPriceView` → `services.assign_sections` (a list per section; `SectionTier.sort_order`, first = default) |
| Seat picker prices | `GET /occurrences/<id>/prices`; `POST /holds` with `tiers: {seat: priceId}` | `PricesView`, `booking/services.py` `create_hold` → `_priced` (stored on `HoldItem.tier`, copied to `OrderItem.tier_name`) |

Tables: Event, PriceTier, SectionTier (section → tier), Occurrence (a date). All guarded by
`has_action("event.manage")`.

**Check the backend**
```python
from venue_ticketing.catalog.models import Event, PriceTier

e = Event.objects.get(name="Demo Concert")
list(e.tiers.values_list("name", "amount_minor"))
e.occurrences.values_list("starts_at", "status")
```

**Read the code:** `catalog/services.py` (`create_event`, `add_tier`, `create_occurrence`),
`catalog/models.py`. Tests: `tests/catalog/`, `frontend/src/Catalog.test.tsx`, `Navigation.test.tsx`.

---

**Deleting a published event** (try it on a throwaway event with a sold ticket)
On the Events list press **Delete**. Choose what happens to sold tickets (**Cancel and refund
everyone**, **Cancel, refund later** or **Keep the tickets**), type the event name and press
**Delete event**. The event leaves the website and the list; **Show removed events** still shows it,
and orders and reports are kept. A manager is asked to get the owner's approval first.
Behind it: `GET`/`POST /admin/events/<id>/removal` → `booking/removal.py` (action `event.delete`).

---

## 5. Publishing, pausing, warnings

**Screen:** the event page → Dates. **Files:** `EventsScreen.tsx`, `ShowingActions.tsx`.

**Do** On a draft date read the warnings. Fix what they say, then **Publish**. Try **Pause sales** and
**Resume sales**, then **Back to draft** and publish again. Add a second date in the same room at the
same time.

**Expect**
- [ ] A draft shows warnings until complete (for example a missing price for a section).
- [ ] After publishing it shows **On sale**. Pause shows **Sales paused**; Resume restores it.
- [ ] The second date shows "The room is already used at this time".
- [ ] Publishing twice does not create seats twice.
- [ ] Published dates cannot be deleted (Delete only appears on drafts).

**Behind the scenes**
`POST /admin/occurrences/<id>/publish|unpublish|pause|resume` → `catalog/views.py` `PublishView`
etc. → `catalog/services.py` `publish_problems` (the warnings) → `publish_occurrence` (creates one
`OccurrenceSeat` per seat with its price, emits `occurrence.published`) → `set_paused`.
`sale_status` turns the stored status plus the sales window into the badge text (Coming soon / On sale /
Sales closed / Paused). The warnings use `register_publish_check` so other apps can add checks.

**Check the backend**
```python
from venue_ticketing.catalog.models import Occurrence, OccurrenceSeat

o = Occurrence.objects.latest("created_at")
o.status, OccurrenceSeat.objects.filter(occurrence=o).count()  # published, 24
```

**Read the code:** `catalog/services.py` `publish_occurrence`. Tests: `tests/catalog/test_occurrences.py`.

---

## 6. Go live

**Screen:** Setup → **Go live**. **Behind the scenes:** `POST /admin/setup/go-live` →
`tenant_setup/services.py` `open_required` / `go_live`.

**Expect**
- [ ] If a required item is open you see "Still to do: …". Otherwise "You are live."
- [ ] Shell: `TenantSettings.load().went_live_at` is filled in afterwards.

---

## 7. Buyer books seats (the main flow)

**Screens (public):** `BuyerEventPage.tsx` → `SeatPicker.tsx` → `FakePayPage.tsx` → `OrderPage.tsx`.

**Do** In a private window open `http://localhost:5173/site`, click the event card. Pick the day and time, choose 2
seats (one in section A and one in B to see two prices), **Hold 2 seats**, enter an email, open
**Read the terms and refund conditions**, tick **I accept the terms**, **Continue to payment**. On the
fake payment page press **Pay**.

**Expect**
- [ ] Seats show held with a countdown; the total matches the prices (80.00 + 50.00 = 130.00).
- [ ] The terms and cancellation windows from Setup appear before paying.
- [ ] After paying the order page lists tickets with QR codes and a PDF link.
- [ ] A second window shows those seats as unavailable.
- [ ] **Fail** on the payment page leaves the order unpaid and the seats return later.
- [ ] After the hold time, running the expire job (section 0) frees held seats.

**Behind the scenes** (this is the most important chain in the system)

| Step | Screen call | Backend |
|---|---|---|
| See seats | `GET /layouts/<id>`, `GET /occurrences/<id>/availability` | `venues` `PublicLayoutView`, `booking/views.py` `AvailabilityView` |
| Hold seats | `POST /holds` | `HoldCreateView` → `booking/services.py` `create_hold`: locks seat rows, `seat_is_free`, creates Hold + HoldItem with an expiry |
| Place order | `POST /orders` | `OrderCreateView` → `create_order`: checks hold, terms accepted, stores prices, Contact, `IdempotencyRecord` (a double click makes one order) |
| Start payment | `POST /orders/<id>/checkout` | `OrderCheckoutView` → `payments/services.py` `start_checkout` → `payments/providers.py` `FakeProvider` returns a `checkout_url` |
| Pay | `POST /payments/fake/<session>/pay` | `payments/views.py` `FakePayView` → `payments.services.handle_event` → `booking.services.finalise_paid_order` |
| After payment | | `finalise_paid_order` calls `tickets/services.py` `issue_ticket` (signed with `tickets/signing.py` `sign_ticket`), marks seats sold, emits `order.paid` |
| Email | (job) | `booking.services.finalise_paid_order` queues `booking.tasks.send_confirmation` after the commit (retries on failure); `booking.tasks.send_missing_confirmations` is the safety net |

**Check the backend**
```python
from venue_ticketing.booking.models import Order, Hold
from venue_ticketing.tickets.models import Ticket

o = Order.objects.latest("created_at")
o.status, o.total_minor, o.items.count()  # paid, 13000, 2
Ticket.objects.filter(order_item__order=o).values_list("status", flat=True)  # two valid
Hold.objects.count()  # holds are released or converted after payment
```
Also look at the Network tab: the `holds`, `orders`, `checkout` calls and their JSON.
- [ ] **Double booking:** hold the same seat in two windows at the same moment. Exactly one wins.

**Read the code:** `booking/services.py` (`create_hold`, `create_order`, `finalise_paid_order`),
`payments/services.py`. Tests: `tests/booking/test_holds.py`, `test_orders.py`, `test_payments.py`;
`frontend/src/Booking.test.tsx`.

---

### 7a. 2D map and 3D view

Needs a confirmed layout in a room with the Auditorium model (section 3).

1. Open the event page, pick a date, and go to the seat step. You see **2D map** and **3D view** buttons.
2. 2D map: seats sit in rows (A to J) with the front at the top. Pick two seats.
3. Press **3D view** (the first press downloads the 3D part, about 8 MB). The same two seats show in blue; free seats are green, taken ones grey.
4. Tap a green seat in 3D: it is added to "Your seats". Tap a blue one: it is dropped.
5. Press **View from seat**: you look at the screen from that seat; drag to look around; **Back to the room** returns.
6. Switch back to **2D map**: the picked seats are still picked. Hold and pay as usual.
7. A room without a model (only old test data) shows no 2D/3D buttons.

## 8. Ticket email and Find my tickets

**Screens:** terminal, `MyTicketsPage.tsx`.

**Do** Read the email in the backend terminal (it is sent as soon as the order is paid). Open `/my-tickets`, enter the
buyer email, **Email me a link**.

**Expect**
- [ ] The ticket email, with the PDF attached and a link to the order page, is in the terminal.
- [ ] The find-my-tickets link is in the terminal and works for about 30 minutes.
- [ ] An email with no orders gets the same neutral answer (no way to learn who has tickets).

**Behind the scenes:** `POST /my-tickets/email-link` → `booking/views.py` `MyTicketsEmailLinkView`
(creates a `TicketListLink` holding only a hash of the token; `booking/services.hash_token`) →
`GET /my-tickets?token=` `MyTicketsView`. Emails print in the terminal because dev uses the console
email backend by default; to send real emails, fill in the Email block of `.env.example` in `.env`.

---

## 9. Buyer cancels and gets a refund

**Screens:** `OrderPage.tsx` + `CodeConfirm.tsx`.

**Do** Open the order link from the email, choose **Cancel my order**, ask for the code (printed in the
terminal), enter it, confirm.

**Expect**
- [ ] The refund shown follows the Setup windows (for example 100% or 50%).
- [ ] The seats become available again on the buyer page.
- [ ] A wrong code is refused. With online cancelling off, no cancel option appears.

**Behind the scenes:** `POST /orders/<id>/cancel-code` (`CancelCodeView`, creates an `OrderCode`,
emails it) → `POST /orders/<id>/cancel` (`CancelView`) → `booking/flows.py` `buyer_cancel` →
`booking/cancellation.py` `cancel_items` (frees seats, voids tickets via `tickets.services.void_tickets`)
→ `payments/refunds.py` `create_refunds` / `process_refund` → emits `order.cancelled` and `order.refunded`.

**Check the backend**
```python
from venue_ticketing.booking.models import Order
from venue_ticketing.payments.models import Refund
from venue_ticketing.events.models import OutboxEvent

Order.objects.latest("created_at").status
Refund.objects.values_list("amount_minor", "status")
OutboxEvent.objects.order_by("-created_at").values_list("type", flat=True)[:5]
```

**Read the code:** `booking/flows.py`, `booking/cancellation.py`, `payments/refunds.py`. Tests:
`tests/booking/test_cancellation.py`, `test_refunds.py`, `test_flows.py`.

---

## 10. Orders (staff)

**Screen:** Orders. **File:** `screens/OrdersScreen.tsx` (list, then `OrderPage` as `#/orders/<id>`).

**Do** Type part of the email or reference in the search box. Open an order. Use **Resend tickets**
(top right), **Correct the email**, **Change a seat**, **Cancel tickets** (tick seats first; optionally
**Also refund**), **Refund**. Press **← Back to orders**; the browser Back works too.

**Expect**
- [ ] Search filters as you type; the status shows as a label.
- [ ] As owner every action works at once. As manager some say "We asked for it" (needs approval, flow 17).
- [ ] **Cancel tickets** is disabled until a seat is ticked.
- [ ] Seat change to a dearer seat offers desk payment, payment link or waive.
- [ ] A refund appears under Refunds with its status; failed ones appear in Approvals under "Refunds
      that need attention".

**Behind the scenes**

| Button | API | Backend |
|---|---|---|
| list / open | `GET /admin/orders?q=`, `GET /admin/orders/<id>` | `booking/staff.py` `OrderListView`, `OrderAdminView` |
| Resend | `POST .../resend` | `ResendAdminView` |
| Correct email | `PATCH .../contact` | `ContactAdminView` → `booking/corrections.py` `correct_email` |
| Change seat | `POST .../seat-changes` | `SeatChangeAdminView` → `start_seat_change`, `complete_paid_change` |
| Cancel | `POST .../cancel` | `booking/staff_cancel.py` `OrderCancelAdminView` → `booking/flows.py` `staff_cancel` |
| Refund | `POST .../refunds` | `OrderRefundAdminView` → `staff_refund` → `payments/refunds.py` |

Each change calls `approvals` (if the role needs approval) and `audit.services.record`.

**Check the backend:** http://localhost:8000/api/v1/admin/audit lists each change with who did it.

**Read the code:** `booking/staff.py`, `booking/corrections.py`. Tests: `tests/booking/test_staff_api.py`,
`test_corrections.py`; `frontend/src/Orders.test.tsx`.

---

## 11. Box office (desk and phone sales)

**Screen:** Box office. **File:** `screens/BoxOfficeScreen.tsx`.

**Do** Pick the showing, tick seats, then pay by **Cash**, **Card machine**, **Payment link**, and once
**Free tickets** (needs a reason).

**Expect**
- [ ] Seats are held for you while choosing and released if you leave.
- [ ] Cash/card sales are paid at once and show "Sale done"; printed tickets are available (flow 13).
- [ ] A payment link order stays unpaid until the buyer pays.
- [ ] A seat held by staff shows as unavailable to buyers.

**Behind the scenes:** `GET /admin/box-office/showings`, `GET /admin/occurrences/<id>/seats`,
`POST /admin/holds`, `POST /admin/sales` → `booking/staff_desk.py` (`SaleView`) → `booking/desk.py`
`staff_hold`, `complete_sale` (`_settle` per method) → `payments/services.py` `record_desk_payment`
or `finalise_free_order`. Orders get `channel = desk/phone`, the staff member and, for free tickets, a reason.

**Check the backend:** `Order.objects.values_list("channel", "status", "total_minor")` shows the channels.

**Read the code:** `booking/desk.py`. Tests: `tests/booking/test_desk.py`, `test_staff_desk_api.py`;
`frontend/src/Desk.test.tsx`.

---

## 12. Reservations

**Screen:** Reservations. **File:** `screens/ReservationsScreen.tsx`.

**Do** Pick a showing, **from seat** / **to seat** (a range such as `A1` to `A4`), who it is for, keep
until a date → **Reserve**. Then **Convert** one to tickets and **Release** another.

**Expect**
- [ ] Reserved seats are unavailable to buyers.
- [ ] Convert makes a paid order and tickets. Release frees the seats.

**Behind the scenes:** `GET/POST /admin/reservations`, `.../<id>/convert`, `.../<id>/release` →
`booking/staff_desk.py` → `booking/reservations.py` `reserve` (`seat_range`, locks), `release`;
`booking/desk.py` `convert_reservation`. Expired ones are freed by `booking.tasks.expire_reservations`.
Tables: Reservation, ReservationSeat.

---

## 13. Printed tickets

**Screen:** Printed tickets → `#/printed` then a ticket sheet. **File:** `screens/PrintedTicketsScreen.tsx`.

**Do** Find an order (desk order), open it, **Print**. Try **New codes (lost or damaged paper)**. Use
**← Back**.

**Expect**
- [ ] A printable sheet (A4, A5 or narrow roll as chosen in Setup), one QR per ticket.
- [ ] After **New codes** the old paper's QR is refused when scanned (flow 14).

**Behind the scenes:** `POST /admin/orders/<id>/print` → `PrintTicketsView` → `booking/desk.py`
`print_tickets` (marks reprints; reissuing replaces the signed code, `tickets/services.issue_ticket`).

---

## 14. Entry: scanners

**Screens:** Scanners (`ScannersScreen.tsx`) and `/scan` (`ScannerPage.tsx`).

**Do** Scanners → name `Door 1` → **Make a code**. In another window open `/scan`, enter the code. Scan a
ticket QR from the order page (laptop webcam). Scan it again. Then **Admit by hand**: search by name,
email or order, type a reason, **Admit seat**. **Revoke** the scanner and try scanning again.

**Expect**
- [ ] First scan: green with seat and event.
- [ ] Second scan: red, saying when it was used.
- [ ] A ticket for another showing, an old reprinted code or garbage is refused with a reason.
- [ ] Manual admission needs a reason and is logged.
- [ ] A revoked scanner stops working. The code works once and expires in 10 minutes.

**Behind the scenes:** `POST /admin/scanners` (`ScannerListView`) → `tickets/scanning.py`
`create_pairing_code`; scanner calls `POST /scanner/pair` → `pair` (returns a device token, only its hash
is stored); `POST /scan/validate` and `/scan/redeem` → `validate` / `redeem` (verifies the signature in
`tickets/signing.verify_token`, entry window, showing, not already used) writes a `ScanLog`;
`GET /admin/tickets?q=` → `find_tickets`; `POST /admin/tickets/<id>/admit` → `admit_manually`.

**Check the backend**
```python
from venue_ticketing.tickets.models import ScanLog, Ticket

ScanLog.objects.values_list("result", "reason").order_by("-created_at")[:5]
Ticket.objects.values_list("status", flat=True)
```

**Read the code:** `tickets/scanning.py`, `tickets/signing.py`. Tests: `tests/tickets/`,
`frontend/src/Scanner.test.tsx`.

---

## 15. Cancel or postpone a showing

**Screen:** the event page → a published date shows **Cancel this date** and **Postpone**.
**File:** `screens/ShowingActions.tsx` (inside `EventsScreen`).

**Do** Postpone one date (try "Keep tickets and seats", then another with "Keep tickets, offer
refunds"), leaving the new date unknown, then **Set new date**. On another published date press
**Cancel this date**, confirm, then **Refund everyone**.

**Expect**
- [ ] A postponed date shows "Postponed" and its new date once set. The call list shows buyers to ring.
- [ ] Cancelling stops sales, cancels every order (progress "Orders cancelled: x of y") and then
      **Refund everyone** starts refunds.
- [ ] Notice emails appear in the terminal after running the jobs.

**Behind the scenes:** `POST /admin/occurrences/<id>/postpone|new-date|cancel|refunds`,
`GET .../postponement`, `.../progress`, `.../call-list` → `booking/staff_cancel.py` →
`booking/showings.py` `announce_postponement`, `set_new_date`, `cancel_occurrence`, `run_cancellation`
(works through orders in batches; a job `booking.run_cancellation` resumes unfinished work),
`refund_showing`. Postponement choices are stored in `Postponement`; notices in `PostponementNotice`.

**Read the code:** `booking/showings.py`. Tests: `tests/booking/test_showings.py`,
`frontend/src/Showings.test.tsx`.

---

## 16. Overview, reports and the daily email

**Screens:** Overview (`OverviewScreen.tsx`), Reports (`ReportsScreen.tsx`).

**Do** Overview, then Reports. Compare totals with what you sold. Change the grouping. Request an
export and download it. In Setup turn the daily report on with your address and time 00:00, then run the
command below.

**Expect**
- [ ] Sold, income, refunds and net match the orders from flows 7 to 15.
- [ ] Desk takings split cash and card by staff member.
- [ ] The CSV downloads and opens cleanly.

**Behind the scenes:** `GET /admin/reports/overview|sales|seats|desk-takings|exports`,
`POST /admin/reports/exports` → `reports/views.py` → `reports/services.py` (`overview`, `sales`,
`desk_takings`, `seats_filled`). Numbers are pre-added per day in `DailySummary` by `compute_day`
(`reports.tasks.build_summaries`); exports run as a job (`build_export`) into `ExportJob`.

```bash
uv run python manage.py shell -c "from venue_ticketing.reports.tasks import build_summaries, send_daily_email; print(build_summaries(), send_daily_email())"
```
The report email appears in the terminal; running it again sends nothing (once per day).

**Read the code:** `reports/services.py`. Tests: `tests/reports/`, `frontend/src/Reports.test.tsx`.

---

## 17. Staff, roles and approvals

**Screens:** Staff and permissions (`StaffScreen.tsx`), Approvals (`ApprovalsScreen.tsx`,
`RefundQueue.tsx`).

**Do** Invite a **Manager** and a **Box office** user (the invitation link prints in the terminal;
open it to set a password). Sign in as each in a private window. As the manager try a **Refund** (it
asks for approval). As the owner open **Approvals**, **Approve**. The manager repeats the refund. Change
a permission in the role table. **Switch off** a person.

**Expect**
- [ ] Box office sees no Setup, Events, Reports income or Staff.
- [ ] The manager's refund creates a request; after approval the manager can finish it.
- [ ] The owner cannot remove their own ability to manage staff or roles.
- [ ] A switched-off person cannot sign in. Changed permissions show a `*` against the starting setting.

**Behind the scenes:** `GET/PATCH /admin/roles`, `GET /admin/staff`, `POST /admin/staff/invitations`,
`PATCH /admin/staff/<id>` → `access/views.py`, `accounts/staff.py`, `accounts/invitations.py` →
`access/services.py` `set_permissions` (guards against locking everyone out). Approvals:
`approvals/services.py` `request_approval` → `approve` / `reject` → the actor later `consume`s the
approval id that the screen sends as `approval_id`.

**Read the code:** `access/catalog.py` (every action and its default mode per role),
`approvals/services.py`. Tests: `tests/access/`, `tests/approvals/`.

---

## 18. The events feed (backend only)

Business events are recorded for the central admin. No central admin runs here, so only confirm they
are written:
```python
from venue_ticketing.events.models import OutboxEvent

OutboxEvent.objects.values_list("type", flat=True).distinct()
```
**Expect** `order.paid`, `order.cancelled`, `order.refunded`, `occurrence.published`, `ticket.scanned`.
Code: `events/services.py` (`emit`, `publish_pending`), `events/central_link.py` (signs and pushes to
central; not active locally).

---

## 19. Automated checks

```bash
uv run pytest
cd frontend && npm test
```
**Expect** every test passes (backend about 744, frontend 152 at last run). A good learning habit: when
you do a flow by hand, open the matching test file listed above and read how it does the same thing.

---

## Suggested order for reading the code

1. `access/catalog.py` and `access/permissions.py` (what the system lets people do).
2. `venues/models.py` → `catalog/models.py` → `booking/models.py` (the data).
3. `catalog/services.py` (`publish_occurrence`), then `booking/services.py` (`create_hold`,
   `create_order`, `finalise_paid_order`), the heart of selling.
4. `payments/services.py` and `payments/refunds.py`.
5. `tickets/signing.py` and `tickets/scanning.py`.
6. `events/services.py` (the outbox).
7. On the frontend: `App.tsx` → `Shell.tsx` → one small screen (`ScannersScreen.tsx`) → `EventsScreen.tsx`.

## Result sheet

| Flow | Pass | Notes |
|---|---|---|
| 1 Sign in and moving around | | |
| 2 Setup | | |
| 3 Rooms | | |
| 4 Events, prices, dates | | |
| 5 Publishing | | |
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
