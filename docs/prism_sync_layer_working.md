# PRISM Sync: context

> Updated 2026-12-08 to prism-sync `main` (commit `c238cdc`, merged as PR #18): women product branch, women order mapping.

PRISM Sync (repo `prism-sync`, Python 3.12, venv in `env/`) keeps **Odoo 17 CE** (the back office:
products, stock, warehouses, fulfilment) and **Saleor 3.23** (the storefront and voice commerce)
in step through **RabbitMQ**. It is asynchronous: events in, a durable queue, one worker per
queue, and the receiving system is always read before it is written.

## Ownership
- Odoo owns products, prices, stock, warehouses and delivery status.
- Saleor owns orders, payments and storefront customers.
- Customers sync both ways, deduplicated by email. Partner reference format: `CUS-…`.

## Odoo → Saleor
1. **Odoo addon** `prism_saleor_connector/` (deployed at `/opt/odoo17/custom-addons`; the user
   restarts Odoo). It writes rows to the `prism_sync_outbox` table **in the same DB transaction**
   as the change, never calling the network itself:
   - `product_sync.py`: cron every 10 min, watermark. Channels by Odoo category: `FMCG / Grocery` → `online`, `fmcg`;
     `All / Women` (parameter `prism_sync.product_sync.women_categ_id` = 22) → `women` only, banner `women`, with `W *`
     attributes and `product_ref` (the Saleor product's `externalReference`); everything else → `online`, `social`,
     `outlet`. While `women_categ_id` is unset, `prism_sync.product_sync.exclude_categ_id` (D-17) skips the women category.
   - `stock_sync.py`: cron every 2 min. Sends free stock per (SKU, warehouse).
   - `partner_sync.py`: new customers.
   - `order_status_sync.py`: `write()` hooks on `sale.order`, `stock.move` and `stock.picking`,
     plus a 5-min safety-net cron. It sends a full order **snapshot**, not a diff, and skips
     unchanged snapshots by hashing them into the idem_key.
2. **Relay** `prism_sync/relay.py`: polls pending outbox rows in id order, validates them
   against `schemas.py`, and POSTs to the ingress `/ingest/odoo/{flow}`. A non-200 rolls the
   batch back, so one stuck row blocks every row behind it.
3. **Ingress** `prism_sync/ingress/` (FastAPI, port 8095): publishes to exchange `prism.sync`
   with confirms, spooling to `var/spool` if the broker is down.
4. **Workers** (Saleor GraphQL):

   | Queue | Worker | What it does |
   |---|---|---|
   | `to_saleor.products` | `worker.py` | products and variants; women payloads go to `handlers/women_products.py` (one product per template, `w-*` attributes, `women` listing only; known SKUs get name and price updates; archived SKUs leave the listing; a women payload with another channel is dead-lettered) |
   | `to_saleor.stock` | `stock_worker.py` | variant stock |
   | `to_saleor.customers` | `customer_worker.py` | Odoo customers into Saleor |
   | `to_saleor.orders` | `order_status_worker.py` + `handlers/order_status.py` | Saleor `orderConfirm`, `orderFulfill` (one fulfilment per Odoo delivery, with tracking), returns, cancel, and `odoo_*` order metadata. Disagreements raise `NeedsReview` and are dead-lettered. |

## Saleor → Odoo
1. **Saleor webhooks** (JWS-signed), defined in `saleor_subscriptions.py` and registered with
   `scripts/register_webhooks.py`:
   - `ORDER_FULLY_PAID` → `saleor.order.paid`.
   - `ORDER_CONFIRMED` → `saleor.order.confirmed`, but **only for cash on delivery**
     (authorizeStatus FULL, chargeStatus NONE). Other confirmed orders get 200 "ignored".
   - `ORDER_CANCELLED`.
   - `CUSTOMER_CREATED`.
2. **Ingress** `POST /webhooks/saleor`: verifies the signature, then maps the body with
   `ingress/mappers.py`. Bad bodies go to `var/rejected`.
3. **Orders worker** `prism_sync/workers/orders.py` (queue `to_odoo.orders`):
   - **paid or confirmed:** create the Odoo `sale.order`, confirm it, and **reserve** the
     delivery. It never validates the delivery. The Saleor channel picks the Odoo sales team and pricelist from
     `deploy/order-worker.json` (not in git; `women` → team 1, pricelist 1).
   - **cancelled:** cancel the Odoo order while its delivery is still open.
   - Voice orders carry `prism.delivery_slot` metadata, which becomes Odoo `commitment_date`
     and `x_delivery_slot`.
4. **Odoo customer worker** `odoo_customer_worker.py` (queue `to_odoo.customers`): creates the
   Odoo partner, then writes the partner reference back to Saleor.

## Slot dispatcher (`prism_sync/slot_dispatcher.py`, polls every 60 s)
- Reads `voice.delivery_slot_bookings` in the prism_sync DB. A booking's `order_number` is the
  Odoo order's `client_order_ref`.
- At slot start minus `SLOT_DISPATCH_LEAD_MINUTES`, it validates the reserved Odoo delivery
  (`button_validate` with `skip_sms`). The order status sync then fulfils the Saleor order.
- Once the Odoo order is delivered or cancelled, it frees the slot exactly once: it sets
  `released_at` on the booking and does `booked - 1` in one transaction.
- Slots more than `SLOT_MAX_OVERDUE_HOURS` overdue are left to the warehouse and logged as
  `overdue`.

## Infrastructure and conventions
- **Odoo access:** reads use read-only SQL (`odoo_postgres.query_sql`, `ODOO_RO_DSN`). Writes go
  only through XML-RPC (`odoo_xmlrpc.OdooClient`), so Odoo's business logic runs.
- **prism_sync PostgreSQL DB** (`SYNC_DSN`): bookkeeping tables `processed_message`,
  `sync_event_log` (every outcome) and `stock_state`, plus the `voice.*` slot tables.
- **Reliability:**
  - Messages carry an idem_key and handlers are idempotent; re-delivery must be safe.
  - Temporary failures retry via `prism.sync.retry.60s`. Anything else goes to the dead-letter
    queue `prism.sync.dead`.
  - `dlq_inbox.py` and the Streamlit DLQ dashboard (`streamlit_app.py`) archive and republish
    dead letters.
- **Shared schemas:** `prism_sync/schemas.py` (pydantic) holds the envelope, payloads and
  `ALLOWED_ACTIONS` used by the ingress, relay and workers. A new flow or action needs updates
  in the schema, mapper, ingress and worker.
- **Topology:** `deploy/rabbitmq-definitions.json`.
- **Settings:** `.env`, documented in `.env.example`.
- **Daemons:** `scripts/start_daemons.sh`, `stop_daemons.sh` and `status_daemons.sh`, with logs
  in `logs/<name>.log`.
  - **They run straight from this checkout.** A daemon that restarts after a branch switch
    loads that branch's code, which once broke the ingress.
- **Tests:** `./env/bin/pytest -q` (~550 tests), using fakes for Odoo, Saleor and the
  databases. RabbitMQ, live-Saleor and live-order tests skip unless configured.
- **Debugging tools:** `scripts/replay_saleor_order.py <number> [--event order_confirmed]`
  re-injects a missed order. `scripts/validate_subscriptions.py` checks webhook queries against
  live Saleor.
- **Design docs:** `README.md` and `docs/`, for example `docs/order_status_sync_research.md`.

## Known limitations
- Refunds are not synced.
- A per-size/colour `price_extra` change in Odoo does not trigger the product sync (only product and template edits do).
- Returns started in Saleor are not synced.
- COD orders stay unpaid in Saleor after delivery.

## Working rules
- Create a feature branch for each change.
- Commit only when asked. Never push or open PRs; the user does that.
- Ask before changing live systems: Saleor webhooks, the shared databases, or restarting daemons.
