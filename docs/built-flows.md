# Built flows: API URLs and diagrams

Covers the flows built through Phase 5. Flow numbers match `backend-architecture.html`.
All paths start with `/api/v1`. Staff paths are under `/api/v1/admin` and need a signed-in session
plus the CSRF header. The permission in brackets is the role action checked for each staff call:
`allowed` runs it, `needs approval` also needs an `approval_id`, `not allowed` gives 403.

Buyer calls need no sign-in. They identify the buyer by the guest cookie (holds) or by the order
token (`?token=` or the `X-Order-Token` header). Diagrams are Mermaid and render on GitHub.

Not covered here: flow 10 (reports) and flow 12 (desk sales) are not built, and the entrance half of
flow 05 (scanning) is Phase 7.

---

## Flow 01: browsing an event and choosing seats

| Method | URL | Who | What it does |
|---|---|---|---|
| GET | `/events` | public | Events with at least one published date |
| GET | `/events/<event_id>` | public | One event: tiers, dates, sale status of each date |
| GET | `/layouts/<layout_id>` | public | Sections and seats in seat order, for drawing the map |
| GET | `/occurrences/<id>/availability` | public | One letter per seat (A, H, S, B, R, O) plus a tag; cached 2 s |
| POST | `/occurrences/<id>/quote` | public | Price a set of seats without holding them |
| GET | `/display-settings` | public | Tenant name, currency format, time zone |

```mermaid
sequenceDiagram
    participant B as Buyer page
    participant API
    B->>API: GET /display-settings
    B->>API: GET /events/{id}
    API-->>B: tiers, dates, sale_status per date
    B->>API: GET /layouts/{layout_id}
    B->>API: GET /occurrences/{id}/availability
    API-->>B: "AAHSA..." + tag (seat order = layout order)
    loop while the buyer picks seats
        B->>API: POST /occurrences/{id}/quote {seat_keys}
        API-->>B: price per seat and total
        B->>API: GET /occurrences/{id}/availability (refresh)
    end
```

---

## Flow 02: who the buyer is, without an account

| Method | URL | Who | What it does |
|---|---|---|---|
| POST | `/my-tickets/email-link` | public | Emails a link to the buyer's orders. The answer is always the same |
| GET | `/my-tickets?token=...` | link | Lists paid orders; the link works once, then a short browser session continues |
| GET | `/orders/<order_id>` | order token | Opens one order |

```mermaid
sequenceDiagram
    participant B as Buyer
    participant API
    participant M as Email
    B->>API: POST /my-tickets/email-link {email}
    API-->>B: 200 "if there are orders we sent a link" (same answer always)
    API->>M: link with one-time token (only if orders exist)
    B->>API: GET /my-tickets?token=...
    API-->>B: paid orders (+ short list-session cookie)
    B->>API: GET /orders/{id}?token=...
    API-->>B: order, seats, tickets
```

---

## Flow 03: holding seats

| Method | URL | Who | What it does |
|---|---|---|---|
| POST | `/holds` | guest cookie | Holds seats, all or nothing. Sets the guest cookie on the first hold |
| GET | `/holds/current` | guest cookie | The guest's running hold, or 404 |
| GET | `/holds/<hold_id>` | guest cookie | State and time left |
| DELETE | `/holds/<hold_id>` | guest cookie | Gives the seats back early |

Supports an `Idempotency-Key` header on `POST /holds`.

```mermaid
sequenceDiagram
    participant B as Buyer page
    participant API
    participant DB as PostgreSQL
    B->>API: POST /holds {occurrence, seat_keys}
    API->>DB: lock seat rows, check all free
    alt every seat free
        DB-->>API: seats marked HELD with expiry
        API-->>B: 201 hold (prices locked, seconds left) + guest cookie
    else any seat taken
        API-->>B: 409 code + the seat_keys that failed (nothing held)
    end
    Note over API,DB: A new hold by the same guest releases the old one.
    Note over API,DB: Celery "booking.expire" (every 60 s) tidies expired holds;<br/>availability never depends on it.
    B->>API: DELETE /holds/{id} (optional, early release)
```

---

## Flow 04: ordering and paying

| Method | URL | Who | What it does |
|---|---|---|---|
| POST | `/orders` | guest cookie | Turns the hold into an order, then starts payment |
| POST | `/orders/<id>/checkout` | order token | Starts another payment attempt (at most 3) |
| GET | `/orders/<id>` | order token | Order state; tickets only once paid |
| POST | `/payments/webhook` | provider | Signed payment notification |
| POST | `/payments/fake/<session>/pay` | dev only | Sends the signed notification the real provider would send |

`POST /orders` body: `hold`, `email`, `name?`, `terms_accepted`, `marketing_consent?`,
`start_checkout?`. Supports `Idempotency-Key`.

```mermaid
sequenceDiagram
    participant B as Buyer page
    participant API
    participant P as Payment provider (fake)
    participant C as Celery
    participant M as Email
    B->>API: POST /orders {hold, email, terms_accepted}
    API-->>B: 201 order + one-time order token + checkout_url
    Note over API,P: The order is saved first, then the payment session is created.<br/>If the provider is down the order still exists: payment_unavailable.
    B->>P: open checkout_url, pay
    P->>API: POST /payments/webhook (signed)
    API->>API: verify signature, ignore repeats, check amount + currency
    alt seats still ours or free
        API->>API: order PAID, seats SOLD, tickets issued, order.paid event saved
        API->>C: send_confirmation job, queued after the commit
        C->>M: confirmation email with PDF
    else seats gone (late payment)
        API->>API: refund as "purchase error" (flow 06)
    end
    B->>API: GET /orders/{id}?token=...
    API-->>B: paid order with tickets
    Note over API: A zero-price order skips the provider and is finalised at once.
```

---

## Flow 05 (built half): tickets

| Method | URL | Who | What it does |
|---|---|---|---|
| GET | `/orders/<id>/tickets.pdf` | order token | One PDF, a page per ticket (paid orders only) |
| GET | `/orders/<id>/tickets/<ticket_id>/qr.svg` | order token | The ticket's QR code |
| POST | `/orders/<id>/resend` | order token | Emails the PDF again |

```mermaid
sequenceDiagram
    participant API
    participant C as Celery beat
    participant M as Email
    API->>API: finalise order: issue one signed ticket per seat (HMAC token)
    API->>M: "booking.send_confirmation" once paid, PDF attached, 5 retries
    C->>API: "booking.send_missing_confirmations" every 5 min
    Note over API,M: Queues again any order still unsent 30 minutes after payment.
```

Scanning and entry (Phase 7) are not built.

---

## Flow 06: cancelling and refunding

Cancelling frees seats and voids tickets. Refunding gives money back. They are separate records and
separate permissions. Staff can do both in one action ("cancel and refund").

**Buyer (site policy, only if the tenant turned it on):**

| Method | URL | What it does |
|---|---|---|
| POST | `/orders/<id>/cancel-code` | Emails a 6-digit code if cancelling is open |
| POST | `/orders/<id>/cancel` `{code}` | Cancels the order and refunds the share the saved rules allow |
| POST | `/orders/<id>/postponement-refund-code` | Emails a code if a postponement refund is on offer |
| POST | `/orders/<id>/postponement-refund` `{code}` | Cancels the order and refunds by the offer's rule, once |

**Staff:**

| Method | URL | Permission | What it does |
|---|---|---|---|
| POST | `/admin/orders/<id>/cancel` | `order.cancel` (plus `refund.create` if refunding) | Cancel some or all seats; optional refund |
| POST | `/admin/orders/<id>/refunds` | `refund.create` | A refund on its own; cancels nothing |
| GET | `/admin/refunds` | `refund.create` | Refunds that need a person |
| POST | `/admin/refunds/<id>/retry` | `refund.create` | Fresh set of attempts |
| POST | `/admin/refunds/<id>/mark-done` `{reference}` | `refund.create` | Paid another way; records the reference |

```mermaid
sequenceDiagram
    participant S as Staff screen
    participant API
    participant DB as PostgreSQL
    participant P as Payment provider
    participant C as Celery
    S->>API: POST /admin/orders/{id}/cancel {seat_keys, reason, refund?, approval_id?}
    API->>API: check order.cancel (and refund.create), spend approvals
    API->>DB: cancel seats, free them, void tickets (one transaction)
    opt refund requested
        API->>DB: save Refund rows first (split across payments)
    end
    API-->>S: updated order
    API->>P: refund(session, amount, idempotency_key = refund id)
    alt provider accepts
        P-->>API: reference, refund SUCCEEDED
    else provider fails
        API->>DB: attempts + 1, status FAILED
        C->>API: "payments.retry_refunds" every 2 min
        Note over API: After 3 attempts: NEEDS_STAFF
        S->>API: GET /admin/refunds, then retry or mark-done
    end
    Note over API: The cancellation stands even if the refund later fails.
```

```mermaid
sequenceDiagram
    participant B as Buyer page
    participant API
    participant M as Email
    B->>API: POST /orders/{id}/cancel-code
    API->>M: 6-digit code (valid 15 min, 5 tries)
    B->>API: POST /orders/{id}/cancel {code}
    API->>API: use code, apply the rules saved on the order at purchase
    API->>API: cancel all seats, save refund, send it
    API-->>B: cancelled + refund amount
```

Refund routes: `purchase_error` (automatic), `staff`, `postponement_offer`, `site_policy`.

---

## Flow 07: setting up a new tenant

| Method | URL | Permission | What it does |
|---|---|---|---|
| GET | `/admin/setup` | `settings.manage` | The checklist and current settings |
| PATCH | `/admin/setup` | `settings.manage` | Change organisation settings (name, currency, zone, cancellation policy...) |
| POST | `/admin/setup/go-live` | `settings.manage` | Go live, refused (400) while a required step is open |

Sign-in and team calls used during setup:

| Method | URL | What it does |
|---|---|---|
| GET | `/auth/csrf` | Sets the CSRF cookie |
| POST | `/auth/login` | Password check |
| POST | `/auth/second-step` | One-time code or recovery code |
| POST | `/auth/totp/setup`, `/auth/totp/confirm` | Authenticator app set up |
| POST | `/auth/invitations/accept` | New staff member sets a password |
| POST | `/auth/logout`, GET `/auth/me` | End session, current user and permissions |
| GET, POST | `/admin/roles`; PATCH, DELETE `/admin/roles/<id>`; POST `/admin/roles/<id>/reset` | Roles and permission modes |
| GET | `/admin/staff`; POST `/admin/staff/invitations`; PATCH `/admin/staff/<id>` | Team |
| GET, POST | `/admin/approvals`; POST `.../<id>/approve`, `/reject`, `/cancel` | Approval requests |
| GET | `/admin/audit` | Audit log |

```mermaid
sequenceDiagram
    participant O as Owner
    participant API
    O->>API: GET /auth/csrf
    O->>API: POST /auth/login {email, password}
    alt role needs a second step
        API-->>O: user data with a flag that a second step is needed
        O->>API: POST /auth/second-step {code}
    end
    API-->>O: signed in
    O->>API: GET /admin/setup
    API-->>O: checklist (organisation, venue, event, staff...)
    O->>API: PATCH /admin/setup {settings}
    O->>API: POST /admin/setup/go-live
    alt a required step is open
        API-->>O: 400 with the message naming what is open
    else all done
        API-->>O: live
    end
```

Known gap: the "payments and email" checklist step is not wired yet.

---

## Flow 08: creating and publishing an event

All need `layout.manage` (venues) or `event.manage` (events), except marking seats out of service
(`seat.mark_out_of_service`).

| Method | URL | What it does |
|---|---|---|
| GET | `/admin/venues` | Locations, rooms and layouts |
| POST | `/admin/locations`, `/admin/rooms`; PATCH `/admin/rooms/<id>` | Create or change them |
| POST | `/admin/layouts` | Empty layout |
| PUT | `/admin/layouts/<id>/seats` | Apply a seat list (a locked layout is copied) |
| POST | `/admin/layouts/<id>/accept`, `/copy` | Accept or copy a layout |
| POST | `/admin/seats/service` | Seats out of service or back |
| GET, POST | `/admin/events`; GET, PATCH `/admin/events/<id>` | Events |
| POST | `/admin/events/<id>/tiers`; PATCH `/admin/tiers/<id>` | Price tiers |
| GET, POST | `/admin/price-templates` | Tier templates copied into new events |
| PUT | `/admin/events/<id>/section-prices` | Tier for each seat section |
| POST | `/admin/events/<id>/occurrences` | New draft date |
| POST | `/admin/events/<id>/bulk-schedule` | Many drafts: days x start times |
| PATCH, DELETE | `/admin/occurrences/<id>` | Move (keeps its ID) or delete a draft |
| POST | `/admin/occurrences/<id>/publish`, `/unpublish`, `/pause`, `/resume` | Sales control |

```mermaid
sequenceDiagram
    participant S as Staff
    participant API
    participant DB as PostgreSQL
    S->>API: POST /admin/locations, /rooms, /layouts
    S->>API: PUT /admin/layouts/{id}/seats {sections, seats}
    S->>API: POST /admin/layouts/{id}/accept
    S->>API: POST /admin/events {name, layout}
    API-->>S: event with tiers copied from templates
    S->>API: PUT /admin/events/{id}/section-prices
    S->>API: POST /admin/events/{id}/occurrences (or bulk-schedule)
    API-->>S: drafts with problems and room clashes listed
    S->>API: POST /admin/occurrences/{id}/publish
    API->>DB: check prices set, room free (with gap), then create seat rows
    alt problems found
        API-->>S: 400 with the message naming the problem
    else ok
        API-->>S: published (layout is now locked)
    end
    Note over API: Sale status (coming soon, on sale, closed...) is worked out from<br/>the database clock on every read. No job opens or closes sales.
```

---

## Flow 09: handling an order

| Method | URL | Permission | What it does |
|---|---|---|---|
| GET | `/admin/orders?q=` | `order.view` | Latest 50 orders, or a search |
| GET | `/admin/orders/<id>` | `order.view` | Order, tickets, seat changes, refunds |
| POST | `/admin/orders/<id>/resend` | `order.resend` | Resend tickets; audited |
| PATCH | `/admin/orders/<id>/contact` | `order.correct_email` | Correct the email; old codes die |
| POST | `/admin/orders/<id>/seat-changes` | `order.change_seat` (+ `order.waive_difference`) | Move one seat |

```mermaid
sequenceDiagram
    participant S as Staff screen
    participant API
    participant DB as PostgreSQL
    participant P as Payment provider
    S->>API: POST /admin/orders/{id}/seat-changes {old_seat, new_seat, settle}
    API->>DB: hold the new seat (buyer keeps the old one for now)
    alt new seat costs the same or less
        API->>DB: swap in one transaction: old freed, old ticket void, new ticket issued
        API-->>S: changed
    else new seat costs more
        alt settle = desk
            API->>DB: record desk reference, then swap
        else settle = waive
            API->>DB: check order.waive_difference approval, then swap
        else settle = link
            API->>P: payment link for the difference, emailed to the buyer
            API-->>S: payment "sent" (old seat kept until paid)
            P->>API: webhook paid, swap now (or refund if the seat was lost)
        end
    end
    Note over API: Celery "booking.expire" frees seats held for links that ran out.
```

---

## Flow 11: postponing and cancelling a date

| Method | URL | Permission | What it does |
|---|---|---|---|
| POST | `/admin/occurrences/<id>/cancel` | `occurrence.cancel` | Stops sales, queues the cancellations |
| POST | `/admin/events/<id>/cancel` | `occurrence.cancel` | Same for every date of an event |
| GET | `/admin/occurrences/<id>/progress` | `order.view` | Orders done and still waiting |
| POST | `/admin/occurrences/<id>/refunds` | `refund.create` | Refund everyone cancelled (separate step) |
| POST | `/admin/occurrences/<id>/postpone` | `occurrence.postpone` | Announce a postponement |
| POST | `/admin/occurrences/<id>/new-date` | `occurrence.postpone` | Give a postponed date its new time |
| GET | `/admin/occurrences/<id>/postponement` | `order.view` | Plan, emails sent, call list |
| GET | `/admin/occurrences/<id>/call-list` | `order.view` | Buyers whose email failed |

Postpone body: `option` (`keep`, `keep_refund`, `start_over`), `new_starts_at?`, `new_ends_at?`,
`refund_until?`, `refund_percent?`, `message?`.

```mermaid
sequenceDiagram
    participant S as Staff screen
    participant API
    participant C as Celery
    participant M as Email
    S->>API: POST /admin/occurrences/{id}/postpone {option, dates?, message}
    API->>API: status POSTPONED, sales stopped, room freed if no date
    API-->>S: plan
    API->>C: booking.send_postponement_notices
    loop batches of 100
        C->>M: email each buyer (marked sent first: at most once)
    end
    Note over C: Failed emails go on the call list.
    opt option = start_over
        API->>C: booking.run_cancellation (batches of 50)
        C->>API: cancel orders, then refunds via flow 06
    end
    S->>API: POST /admin/occurrences/{id}/new-date {new_starts_at, new_ends_at}
    API->>API: same occurrence ID and tickets, sales times shift, back on sale
    API->>C: send "date set" notices
    Note over C: "booking.resume_showing_jobs" (every 3 min) restarts any batch<br/>that stopped half way.
```

```mermaid
sequenceDiagram
    participant S as Staff screen
    participant API
    participant C as Celery
    S->>API: POST /admin/occurrences/{id}/cancel {reason}
    API->>API: status CANCELLED, release holds, expire unpaid orders
    API->>C: booking.run_cancellation
    C->>API: cancel seats of each paid order in batches, email buyers
    S->>API: GET /admin/occurrences/{id}/progress
    API-->>S: total and remaining
    S->>API: POST /admin/occurrences/{id}/refunds (when ready)
    API-->>S: refunds started (nobody is refunded twice)
```

---

## Background jobs (Celery beat)

| Task | Every | Purpose |
|---|---|---|
| `events.publish_pending` | 5 s | Delivers saved outbox events |
| `booking.expire` | 60 s | Expires holds and unpaid orders |
| `payments.retry_refunds` | 120 s | Sends or retries refunds that are due |
| `booking.resume_showing_jobs` | 180 s | Restarts stopped cancellation or notice batches |
| `booking.send_missing_confirmations` | 300 s | Queues failed or unfinished confirmation emails again |
| `booking.expire_reservations` | 300 s | Warns 24 hours before a reservation ends and releases ended ones |

On demand: `booking.send_confirmation` (when an order is paid), `booking.run_cancellation`, `booking.send_postponement_notices`.

## Other endpoints

`GET /health/live`, `GET /health/ready`, `GET /metrics` (bearer token). The OpenAPI schema is generated with
`manage.py spectacular`; it is not served at a URL yet.

## Phase 6: box office and reservations (flow 12)

All URLs are under `/api/v1/admin/` and need a signed-in staff user.

| Action | URL | Permission |
|---|---|---|
| Showings to sell for | `GET box-office/showings` | `order.sell_desk` or a reservation action |
| Seat map as staff see it (reserved = `R`) | `GET occurrences/<id>/seats` | same |
| Seats from "F1" to "F20" | `GET occurrences/<id>/seat-range?first=F1&last=F20` | same |
| Staff hold | `POST holds`, `GET holds/current`, `DELETE holds/<id>` | `order.sell_desk` |
| Sell (cash, card machine, link, free) | `POST sales` | `order.sell_desk`; free needs `order.complimentary`, a new price needs `order.discount` |
| Reservations | `GET/POST reservations`, `POST reservations/<id>/release`, `POST reservations/<id>/convert` | `reservation.create`, `.release`, `.convert` |
| Open staff sales early | `POST occurrences/<id>/staff-sales` | `occurrence.open_staff_sales` |
| Print or reprint tickets | `POST orders/<id>/print` (`{"reissue": true}` for new codes) | `order.sell_desk` |
| Ticket code image | `GET orders/<id>/tickets/<ticket>/qr.svg` | `order.view` |

Background job: `booking.expire_reservations` (every 5 minutes) warns staff 24 hours before a reservation ends and releases it when it ends or when sales close.

```mermaid
sequenceDiagram
    participant S as Staff screen
    participant A as API
    participant D as Database
    S->>A: POST holds (seat keys)
    A->>D: lock seats in order, hold for the staff member
    S->>A: POST sales (method, optional email)
    A->>D: one transaction: order, desk payment (once), sell seats, issue tickets
    A-->>S: order
    S->>A: POST orders/id/print
    A->>D: count the print (reprint flagged)
    A-->>S: tickets, paper size, code images
```

```mermaid
sequenceDiagram
    participant M as Manager
    participant A as API
    participant D as Database
    M->>A: POST reservations (seats, holder, end date)
    A->>D: lock showing, reserve seats (draft: saved, created reserved at publish)
    Note over D: never later than sales closing
    M->>A: POST reservations/id/convert
    A->>D: reserved seats, then held, then order, then sold
    Note over D: a second convert finds no seats and is refused
```

## Phase 7: scanner and entry (flow 05, scanning half)

| Action | URL | Who |
|---|---|---|
| Make a pairing code, list devices | `POST/GET /api/v1/admin/scanners` | `scanner.manage` |
| Revoke a device | `POST /api/v1/admin/scanners/<id>/revoke` | `scanner.manage` |
| Pair a device | `POST /api/v1/scanner/pair` (`{"code": ...}`) | the one-time code |
| Today's showings | `GET /api/v1/scan/occurrences` | device token |
| Check without using | `POST /api/v1/scan/validate` | device token |
| Admit once | `POST /api/v1/scan/redeem` (`{"occurrence", "token"}`) | device token |
| Find a ticket | `GET /api/v1/admin/tickets?q=` | `ticket.admit_manual` |
| Admit by hand | `POST /api/v1/admin/tickets/<id>/admit` (`{"reason"}`) | `ticket.admit_manual` |

The device token goes in `Authorization: Device <token>`. The scanner page is `/scan` in the web app. Entry opens `entry_opens_minutes` (a tenant setting, default 120) before the start and closes when the showing ends.

```mermaid
flowchart TD
    T["Code read from the QR"] --> S{"Signature valid, ticket exists?"}
    S -- no --> R1["Refused: unknown (logged)"]
    S -- yes --> K{"This showing?"}
    K -- no --> R2["Refused: wrong showing, shows which"]
    K -- yes --> P{"Showing still running?"}
    P -- no --> R5["Refused: cancelled or postponed"]
    P -- yes --> W{"Entry window open?"}
    W -- no --> R3["Refused: not open yet / closed"]
    W -- yes --> V{"One conditional update: still valid?"}
    V -- no --> R4["Refused: void, or already used with first time"]
    V -- yes --> OK["Accepted: marked used, seat shown"]
```

## Phase 8: reports (flow 10)

All URLs are under `/api/v1/admin/reports/`.

| Report | URL | Permission |
|---|---|---|
| Today, next showings, attention | `GET overview` | `report.view_sales` or `order.sell_desk` (money only with `report.view_sales`) |
| Sales by day, showing, channel or tier | `GET sales?group=&date_from=&date_to=` | `report.view_sales` |
| Seats filled | `GET seats` | `report.view_sales` or `order.sell_desk` |
| Desk takings | `GET desk-takings` | `report.view_sales` |
| Entry by 15-minute slot | `GET entry/<showing>` | `report.view_sales` or `order.sell_desk` |
| Exports | `GET/POST exports`, `GET exports/<id>/download` | `report.export`; contacts need `report.export_contacts` |

Days follow the tenant's time zone. Today is counted live from the orders. Finished days are summarised by `reports.build_summaries` (every 30 minutes, filling any missed days) and never rewritten. A refund or cancellation counts on the day it happens. `reports.send_daily_email` (every 15 minutes) sends yesterday's report once, after the hour the tenant chose.

```mermaid
flowchart TD
    O["Orders, refunds, scans"] --> L["Live: today"]
    O --> N["Nightly job: one summary per finished day"]
    L --> P["Overview and Reports screens"]
    N --> P
    N --> E["Daily email, once per day"]
    N --> X["CSV exports, expire after 24 hours"]
```

## Phase 9: central admin and operations

One more deployment runs the same code with `CENTRAL_ADMIN_ENABLED=true`. It serves the central
endpoints and shows the central screens; in every other deployment those endpoints answer 404 and
the menu entries stay hidden. Tenants only push outwards, so the central admin never reads a
tenant's database.

| What | URL | Who |
|---|---|---|
| Receive a batch of events | `POST /api/v1/central/ingest/events` | A tenant, signed |
| Receive a heartbeat (answers with the tenant's features) | `POST /api/v1/central/ingest/heartbeat` | A tenant, signed |
| Tenants with live health, add, change | `GET/POST /api/v1/admin/central/tenants`, `PATCH .../tenants/<id>` | `central.view` / `central.manage` |
| Packages | `GET/POST /api/v1/admin/central/packages`, `PUT .../packages/<id>` | same |
| Releases and rollout | `GET/POST /api/v1/admin/central/releases`, `POST .../rollouts/<id>/approve` | same |
| Recent events and health changes | `GET /api/v1/admin/central/feed` | `central.view` |
| Tenant health for Prometheus | `GET /central/metrics` (bearer token) | The observability stack |

Signed requests carry `X-Tenant-Id`, `X-Timestamp` and `X-Signature` (HMAC-SHA256 of
`timestamp.body` with the tenant's secret). A request older than five minutes is refused.

Tenant side: `events.send_to_central` (every 30 seconds) sends events not yet accepted, oldest first,
and marks them sent only after the central admin answers. `events.send_heartbeat` (every minute)
reports version, waiting events, database and cache health, and stores the features it gets back.
Central side: `central.check_tenants` (every minute) marks a tenant late after 3 minutes and silent
after 10.

```mermaid
flowchart LR
    T["Tenant: outbox table"] -->|"signed batch, every 30 s"| C["Central admin"]
    T -->|"signed heartbeat, every minute"| C
    C -->|"answer: features for this tenant"| T
    C --> P["Packages and feature switches"]
    C --> R["Releases: one tenant at a time"]
    C --> M["/central/metrics to Prometheus"]
```

Feature switches: `desk_sales`, `reservations`, `scanning`, `reports`, `exports`. A tenant without a
package has everything. A switched-off feature answers 403 "This feature is not part of your plan."
Rollout: a release is approved for a tenant only when every tenant before it has the new version and
is healthy. Observability config is in `ops/observability/`.
