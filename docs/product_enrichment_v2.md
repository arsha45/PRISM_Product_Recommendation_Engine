# Product Enrichment — Product Requirements Document

| Item | Value |
|---|---|
| Version | 2.0 (restructured rewrite of v1.0) |
| Status | Draft, for release review. 8 of 10 decisions made on 2026-12-03 (§12). |
| Date | 2026-12-03 |
| Owner | _To be named_ |
| Scope | MCP server package `mcp_server/product_enrichment` and Odoo 17 module `prism_product_enrichment` |
| Basis | Derived from the implementation. It records what the code does, then lists the gaps. It does not describe planned features. |
| Writing standard | ASD-STE100 (Simplified Technical English) |

## Source baseline

| Component | Source read |
|---|---|
| MCP server package | `mcp_server/product_enrichment/` (branch `signalwatch`, commit `fd8647c`) |
| MCP server wiring | `mcp_server/server.py`, `mcp_server/config.py`, `mcp_server/common/auth.py`, `.env.example` |
| Odoo module | `prism_odoo/custom-addons/prism_product_enrichment/` (commit `e10e702d`). This folder is an import of `/opt/odoo17`. |
| Tests | `tests/product_enrichment/` |

> **Note:** The author could not read `/opt/odoo17/custom-addons` on the live server (owner `odoo17`, mode `750`), so this document uses the `prism_odoo` import. Compare the import with the live server before you use this document for a release decision (see V-01).

## How to read this document

| You are… | Read |
|---|---|
| A decision-maker | §1 At a glance, §11 Known issues, §12 Decisions |
| A product owner or review lead | §2 Problem and goals, §4 Workflows, §6 Business rules |
| An engineer | §3 Solution, §5 Requirements, §7 Interfaces, §9 Errors |
| An operator (deploy and run) | §8 Non-functional requirements, §10 Configuration, §11 Known issues |

## Terminology

This document uses these terms with one meaning only.

| Term | Meaning |
|---|---|
| **Odoo module** | The Odoo 17 add-on `prism_product_enrichment`. |
| **Enrichment API** | The HTTP service in `api.py`. Default port 8110. |
| **MCP server** | The shared server "Retail-Shared-MCP". Default port 8000. It serves the MCP tools. |
| **MCP tool** | One of `list_enrichment_categories`, `enrich_product`, `enrich_products`. |
| **Vision model** | The multimodal LLM that analyses the product image. |
| **Integration user** | The Odoo user that the MCP server uses to read and write products over XML-RPC. |
| **Shared token** | `ENRICH_API_TOKEN`. Odoo sends it to the Enrichment API. |
| **Agent token** | `PRODUCT_ENRICH_TOKEN`. An RS256 JWT that the Enrichment API sends to the MCP server. |
| **Proposal** | The AI values for one product. The system stores them in the `ai_*` fields. |
| **Native field** | A standard Odoo product field, for example `name`, `list_price` or `description_sale`. |
| **Reviewer** | An Odoo user who accepts or rejects a proposal. |
| **Category** | An enrichment category, for example "Electronics". It selects the prompt rules. It is not the Odoo product category. |
| **File job** | One background run of a CSV upload in the Enrichment API. |
| **Group** | On the file path: all CSV rows with the same category and the same image URL. One group gets one model call. |
| **FR / KI / OD / V / W** | Functional requirement / known issue / decision / item to verify / work item. |

---

## 1. At a glance

**What it does.** Product Enrichment fills product attributes from the product image. A vision model reads the image and the stored product data. It proposes values for a set of attributes that depends on the category (for example brand, colour, material, title, description). It also flags conflicts, personal data (PII), price anomalies and low confidence.

**Main principle.** The AI never changes live product data. It writes a proposal to separate `ai_*` fields. A reviewer accepts or rejects the proposal in Odoo. Only an accepted proposal changes native fields.

**Three ways to start.** One product (form button), up to 20 selected products (list action), or a CSV file (background job).

### 1.1 Key numbers

| Item | Value |
|---|---|
| Categories enabled in the MCP code | 5. Only 2 (Electronics, FMCG) work end to end. See KI-01. |
| Categories in the pilot | Electronics only (OD-01). |
| Model calls | 1 per product (Odoo path). 1 per group (file path). |
| Auto-approval rule | Confidence ≥ 70, and no conflict, no PII, no price anomaly. |
| Bulk selection limit | 20 products per action. |
| File limits | 25 MB, 500 distinct images, 50 SKUs per image. |
| Odoo wait time | 130 s (single product), 120 s (file upload). |

### 1.2 Release readiness

The core flow works for Electronics and FMCG. The pilot runs Electronics only (OD-01). Resolve or formally accept these issues before release. Section 11 has the full list. Section 12.1 has the work items.

| ID | Issue | Severity | Decision |
|---|---|---|---|
| KI-01 | 3 of the 5 enabled categories cannot be saved in Odoo. The model call runs and costs tokens first. | Blocker | Electronics-only pilot (OD-01). Configuration change only. |
| KI-02 | Odoo has no field for `season_climate` (Apparel, Sporting Goods). | Blocker | Not in pilot scope (OD-01). |
| KI-03 | Odoo can stop waiting while the MCP tool still runs and later saves. | High | Make enrichment asynchronous (OD-04). |
| KI-04 | The Odoo worker time limit can stop single and bulk requests. | High | Same fix as KI-03. Until then, verify V-02. |
| KI-05 | Conflict rows can show as normal changes and be ticked by default. | High | No decision needed. Engineering fix (W-09). |
| KI-06 | The file path downloads any image URL. There is no host allow-list. | High | Host allow-list and private-address block (OD-05). |
| KI-07 | Some compliance-relevant fields are AI-writable and "never null". | High | Supplier-only (OD-03). |
| KI-08 | `auto_approved` proposals have no next step and the default view hides them. | High | "Ready to accept" (OD-02). |

---

## 2. Problem, users and goals

### 2.1 Business problem

Supplier product data is often incomplete or wrong. Common problems are:

- Missing attributes, for example brand, colour, size or material.
- Poor titles and placeholder descriptions.
- Stored values that the image contradicts.
- Personal information (PII) in description text.
- Prices that are not possible for the product type.

Manual correction of a large catalogue is slow. The system uses the image to fill gaps, find conflicts and flag quality problems. A human review step keeps control of the final data.

### 2.2 Users

| User | Need | Main actions |
|---|---|---|
| Catalogue user (sales or content team) | Fill missing attributes quickly. | Enrich one product, a selection, or a CSV file. |
| Reviewer | Decide quickly and safely which values go live. | Read the change table, edit values, accept or reject. |
| Odoo administrator | Connect Odoo to the service. | Set the API URL and the shared token. |
| Operator (DevOps) | Run, secure and monitor the services. | Start services, issue the agent token, read logs and cost. |

> **Note:** In the code, the catalogue user and the reviewer are the same Odoo role. No group limits the actions. See KI-12.

### 2.3 Goals

| ID | Goal | Status in code |
|---|---|---|
| G1 | Propose attribute values from one product image, per category. | Met for Electronics and FMCG (KI-01, KI-02). |
| G2 | Flag conflicts, PII, price anomalies and low confidence for human review. | Met. Conflict marking on rows is weak (KI-05). |
| G3 | Never change native fields without a reviewer action. | Met. |
| G4 | Process catalogue CSV files in the background, with one model call per distinct image. | Met. Jobs are not persistent (KI-13). |
| G5 | Never let the model propose safety, regulatory or identity fields. | Partly met (KI-07). |
| G6 | Record the token usage and the estimated cost of each model call. | Met. Check the price settings (KI-19). |

### 2.4 Non-goals (not in the code)

- Scheduled (cron) enrichment. All enrichment starts from a user action or a direct API call.
- Automatic application of `auto_approved` proposals to native fields.
- Persistent storage of file job progress.
- A retry queue for failed products.

### 2.5 Success metrics

The code does not define success metrics or targets. The data below already exists, so these metrics can be measured now. The targets are an open decision (OD-10).

| Metric | Definition | Data source |
|---|---|---|
| Acceptance rate | accepted ÷ (accepted + rejected) | `ai_enrichment_state` |
| Fill gain | "New" change rows (empty `before`) per enriched product | `ai_enrichment_changes` |
| Review load | Share of results with `needs_review` = true | Usage log, `ai_enrichment_state` |
| Cost per product | Sum of `cost_usd` ÷ products enriched | Usage log |
| Failure rate | `status = error` ÷ model calls. Also the share of `unreadable_json`. | Usage log |
| Latency | p50 and p95 of `seconds` | Usage log |

---

## 3. Solution overview

### 3.1 How it works

1. A user starts enrichment in Odoo.
2. Odoo sends the request to the Enrichment API. The API calls an MCP tool on the MCP server.
3. The MCP tool reads the product and its image from Odoo. On the file path, it downloads the image from the CSV URL.
4. The tool sends the image and a category prompt to the vision model, then checks the reply.
5. The tool writes the proposal to the `ai_*` fields. A reviewer accepts or rejects it.

### 3.2 Components

| Component | Runtime | Responsibility |
|---|---|---|
| Odoo module | Odoo 17 server | User interface, triggers, review and acceptance. It writes native fields on acceptance. |
| Enrichment API | Starlette + Uvicorn (`python -m mcp_server.product_enrichment.api`) | HTTP entry point for Odoo. Checks the shared token, validates requests, runs file jobs, calls MCP tools. |
| MCP server | FastMCP over Streamable HTTP (`mcp_server/server.py`) | Hosts the MCP tools. Checks the agent token and allows only granted tools. |
| Enrichment core | Python package `mcp_server/product_enrichment` | Reads products, builds prompts, calls the vision model, interprets results, saves proposals. |
| Vision model | LiteLLM gateway (default) or OpenAI | Analyses the image and returns JSON. |
| Odoo XML-RPC | `/xmlrpc/2/common`, `/xmlrpc/2/object` | Read and write access for the integration user. |

### 3.3 Communication

| From | To | Protocol | Authentication |
|---|---|---|---|
| Odoo module | Enrichment API | HTTP (JSON or multipart), Python `requests` | `Authorization: Bearer <ENRICH_API_TOKEN>`. Odoo stores the token in `ir.config_parameter`. |
| Enrichment API | MCP server | MCP Streamable HTTP (`langchain_mcp_adapters` `MultiServerMCPClient`) | `Authorization: Bearer <PRODUCT_ENRICH_TOKEN>`. RS256 JWT, `sub=product_enrichment`. |
| MCP tool | Odoo | XML-RPC (`xmlrpc.client`) | Integration user login and API key (`ODOO_USER`, `ODOO_API_KEY`). |
| MCP tool | Vision model | OpenAI-compatible chat API (`langchain_openai.ChatOpenAI`) | `LITELLM_API_KEY` or `OPENAI_API_KEY`. |
| MCP tool (file path) | Image host | HTTP GET (`httpx`), follows redirects | None. |

### 3.4 Data flow

The Odoo module starts the request. The MCP tool reads and writes the product through Odoo's own XML-RPC API. The Enrichment API does not touch Odoo data.

```
 Odoo UI (user action)
   │
   │ 1. POST /enrich  or  POST /enrich-file      (Bearer ENRICH_API_TOKEN)
   ▼
 Enrichment API  :8110
   │
   │ 2. MCP call_tool enrich_product / enrich_products   (Bearer PRODUCT_ENRICH_TOKEN)
   ▼
 MCP server  :8000  ── tool grant check (TOOL_ACCESS["product_enrichment"])
   │
   ├─ 3. XML-RPC read product.template (+ image_1920, ai_* fields)  ──► Odoo
   │     or HTTP GET image_url (file path)                          ──► image host
   ├─ 4. Vision model call (image + prompt)                         ──► LiteLLM / OpenAI
   ├─ 5. Interpret JSON → proposal
   └─ 6. XML-RPC write ai_* fields on product.template              ──► Odoo
   │
   │ 7. Result (JSON) back to the Enrichment API, then to Odoo
   ▼
 Odoo UI reloads; reviewer accepts or rejects
```

### 3.5 Trust model

- Only the Odoo server calls the Enrichment API. The shared token stays on the Odoo server.
- Browsers must not reach the Enrichment API port (comment in `api.py`).
- The MCP server shows and allows only the three enrichment tools to the `product_enrichment` agent.
- The shared MCP database user is read-only, and product images are in the Odoo filestore. For these reasons, product data goes through XML-RPC with a dedicated integration user.

### 3.6 Triggers

| Trigger | Where | Path |
|---|---|---|
| **Enrich with AI** button | Product form header. Visible only when the product has an image. | Single product, synchronous |
| **AI: Enrich selected** server action | Product list, Actions menu | Up to 20 products, one by one, synchronous |
| **Upload Product File** button | Product Enrichment list header | CSV file job, asynchronous |
| Direct API call | Any client with the shared token | `POST /enrich` or `POST /enrich-file` |

### 3.7 Code map (MCP package)

| File | Responsibility |
|---|---|
| `tools.py` | Registers the three MCP tools. Converts exceptions to error envelopes. |
| `enrich.py` | Core flow: read, build input, prompt, model call, interpret, save. Holds `AI_WRITABLE` and `AUTO_APPROVE_CONFIDENCE`. |
| `api.py` | Enrichment API (Starlette). Token check, validation, file jobs, MCP client. |
| `file_input.py` | CSV parsing, column mapping, work planning. |
| `prompt_builder.py` | Loads the field dictionary. Builds a category config and the prompt. |
| `prompt_base.py` | JSON output template, field placeholders, label-only rule text. |
| `configs/field_dictionary.yaml` | Category rules: role, field tiers, hints, thresholds, PII and conflict fields, examples. |
| `categories.py` | Enabled categories and the alias map to dictionary keys. |
| `vision.py` | Image preparation and the vision model call. |
| `odoo_client.py` | XML-RPC client for the integration user. |
| `settings.py` | `ENRICHMENT_CATEGORIES` and Odoo connection settings. |
| `logger.py` | Rotating log file and usage JSONL with cost estimate. |

---

## 4. User workflows

### 4.1 Workflow A — Single product

*As a catalogue user, I want to enrich one product from its image, so that I do not type missing attributes by hand.*

1. The user opens a product and clicks **Enrich with AI**.
2. The Odoo module (`_ai_enrich_one`) reads `prism_product_enrichment.api_url` and `prism_product_enrichment.api_token`.
3. If a setting is empty, the module stops with "Product enrichment is not set up…".
4. If the product has no image, the module stops with "Add a product image first; the AI analyses it."
5. The module uses `ai_enrichment_category`. If it is empty, the module uses "Electronics".
6. The module sends `POST {api_url}/enrich` with `{"product_id": <id>, "category": <category>}`. Timeout: 130 s.
7. The Enrichment API checks the bearer token. It validates that `product_id` is a positive integer and `category` is a non-empty string.
8. The Enrichment API calls the MCP tool `enrich_product` with `save=true` (the tool default).
9. The MCP tool checks that the category is enabled.
10. The MCP tool reads the product over XML-RPC: the native fields in `READ_FIELDS` and the `ai_*` fields of the category.
11. If the product does not exist or has no image, the tool returns `status: "error"`.
12. The tool builds the product input (`build_product`, §6.8).
13. The tool builds the prompt from the field dictionary (`build_enrichment_prompt`, §7.8).
14. The tool resizes the image to a maximum side of 800 px and converts it to a JPEG data URL (quality 85).
15. The tool calls the vision model with the image and the prompt.
16. The tool parses the JSON reply and interprets it (`interpret`, §6.3).
17. The tool records the model call in the usage log.
18. The tool saves the proposal on the product (`save_proposal`, §6.6).
19. The Enrichment API returns HTTP 200 for a result, or HTTP 422 for a tool-level error.
20. The Odoo module clears its record cache and reloads the form. The **AI Enrichment** tab shows the proposal.

### 4.2 Workflow B — Bulk selection

*As a catalogue user, I want to enrich a small selection of products in one action.*

1. The user selects products in a product list and runs **AI: Enrich selected**.
2. If the user selects more than 20 products, the module stops with "Select at most 20 products at a time."
3. The module runs Workflow A steps 2–20 for each product, one after the other, in the same request.
4. The module catches each `UserError`. A failure does not stop the next product.
5. The module shows one notification: "N of M products enriched." It adds up to 5 failure lines.
6. If one or more products failed, the notification is a sticky warning.

### 4.3 Workflow C — CSV file upload

*As a catalogue user, I want to upload a supplier CSV file and enrich all its products in the background.*

1. The user opens **Sales › Products › Product Enrichment** and clicks **Upload Product File**.
2. The user selects a `.csv` file. The user keeps or clears **Save proposals to products** (default: on).
3. The module checks that a file is present, that the name ends with `.csv`, and that the size is 25 MB or less.
4. The module sends `POST {api_url}/enrich-file` as multipart form data (`file`, `save`). Timeout: 120 s.
5. The Enrichment API parses the CSV (`file_input.parse_csv`, §7.7).
6. The Enrichment API calls `list_enrichment_categories` to get the enabled categories.
7. The Enrichment API plans the work (`file_input.plan`):
   - It skips rows with no SKU, a duplicate SKU, a category that is not enabled, or no image URL.
   - It groups the other rows by `(parent_category, image_url)`.
8. If the file has more distinct images than `ENRICH_MAX_IMAGES` (default 500), the API returns HTTP 400.
9. The API creates a file job in memory and starts it as an asyncio task. It returns HTTP 202 with the job view.
10. The module stores the job id and shows a summary table. The wizard does not keep the file.
11. The file job runs up to `ENRICH_FILE_PARALLEL` groups at the same time (default 4).
12. For each group, the API calls the MCP tool `enrich_products` with up to 50 rows.
13. The MCP tool downloads the image (timeout 30 s) and prepares it.
14. The MCP tool builds one prompt from the **first row** of the group and makes one vision model call.
15. The MCP tool applies the result to every row (`_row_result`):
    - If a row states `colour_raw` or `size`, the row value wins. The tool removes these fields from the proposed attributes.
    - The tool keeps a change for `colour_raw` or `size` only if it is a conflict.
16. If `save` is true, the tool finds the product template of each SKU. It matches the SKU against `product.product.default_code`, archived variants included.
17. The tool saves the proposal once per template (§7.5, `saved` values).
18. The API adds the results to the job counters. The user clicks **Refresh** to see progress (`GET /jobs/{id}`).
19. When all groups finish, the job state changes to `done`. The **Review products** button opens the review list.

### 4.4 Workflow D — Review and acceptance

*As a reviewer, I want to see what the AI wants to change, correct it, and accept only the correct values.*

1. The **Product Enrichment** menu opens the product list with the filter **Pending AI review**.
2. The reviewer opens a product. The **AI Enrichment** tab shows the category, state, confidence, date, remark and a change table.
3. The change table (`ai_changes` widget) shows each change with a type badge:
   - **New** (green): the field was empty before.
   - **Changed** (blue): the field had a value.
   - **Conflict** (amber): the image contradicts the stored value.
4. While the state is `pending_review`, the reviewer can tick or clear each row and edit the proposed value.
5. Conflict rows are not ticked by default.
6. The widget stores the ticks (`apply`) and edits (`after`) in `ai_enrichment_changes`.
7. The reviewer clicks **Accept AI** (form) or runs **AI: Accept selected** (list).
8. `action_ai_accept` processes only products in `pending_review`. It writes each ticked row with a non-empty value to native fields (§6.5).
9. The module sets `ai_enrichment_state` to `accepted`.
10. If some values were not applied, the module shows a sticky warning with up to 5 notes.
11. To reject, the reviewer clicks **Reject AI** or runs **AI: Reject selected**. The module sets the state to `rejected` for `pending_review` products only. The `ai_*` values stay on the product.

---

## 5. Functional requirements

Status values: **Met** (the code does it), **Partly** (the code does it with a gap), **Gap** (the code does not do it).

| ID | Requirement | Status | Ref |
|---|---|---|---|
| FR-01 | The user must be able to enrich one product from the product form. The button must show only when the product has an image. | Met | §4.1 |
| FR-02 | The system must use the product's enrichment category. If it is empty, it must use Electronics. | Met | §4.1 |
| FR-03 | The user must be able to enrich up to 20 selected products in one action. One failure must not stop the others. The system must show one summary. | Partly | §4.2, KI-04 |
| FR-04 | The system must accept a CSV file of 25 MB or less, validate its columns, and skip invalid rows with a reason. | Met | §4.3, §7.7 |
| FR-05 | The system must make one model call per group (category + image URL). | Met | §4.3 |
| FR-06 | The system must limit a file to 500 distinct images and 50 SKUs per image. | Met | §8.1 |
| FR-07 | The system must run file jobs in the background and report progress on request. | Partly | §8.2, KI-13 |
| FR-08 | Variant colour and size from the file must win over the image. | Met | §6.9 |
| FR-09 | The MCP tool must store each proposal in `ai_*` fields only. It must never write a native field. | Met | §6.6 |
| FR-10 | The system must show each change as New, Changed or Conflict. The reviewer must be able to tick, clear and edit each row. | Met | §4.4 |
| FR-11 | Conflict rows must not be ticked by default. | Partly | KI-05 |
| FR-12 | On acceptance, the system must write only ticked, non-empty values to native fields. | Met | §6.5 |
| FR-13 | On rejection, the system must not change a native field. | Met | §4.4, KI-09 |
| FR-14 | A result must go to review if there is a conflict, PII, a price anomaly, no numeric confidence, or confidence below 70. | Met | §6.3 |
| FR-15 | If the model reports PII, the system must replace the proposed values with the PII-free values. | Met | §6.3 |
| FR-16 | The system must not propose identity, safety or regulatory fields. | Partly | §6.2, KI-07 |
| FR-17 | The system must accept only enabled categories and name the enabled ones in the error. | Partly | §6.1, KI-01 |
| FR-18 | Odoo must authenticate to the Enrichment API with a shared token of 24 characters or more. | Met | §8.3 |
| FR-19 | The Enrichment API must authenticate to the MCP server with an agent JWT. The agent must see and call only the three tools. | Met | §8.3 |
| FR-20 | The system must log each model call with its token counts and estimated cost. | Met | §7.9 |
| FR-21 | The system must not log image data, tokens or secrets. | Met | §8.6 |
| FR-22 | The system must show clear user messages for set-up, network, authentication and validation errors. | Met | §9.1 |

---

## 6. Business rules

### 6.1 Categories

A category is enabled only if both conditions are true:

1. `ENRICHMENT_CATEGORIES` lists it. The code default lists all five.
2. Its alias has a block in the field dictionary.

| Request name | Dictionary key | Price anomaly threshold (₹) | Odoo can save it? |
|---|---|---|---|
| Electronics | Electronics | 100,000 | Yes |
| FMCG | FMCG | 5,000 | Yes |
| Apparel | Apparel | 10,000 | No (KI-01, KI-02) |
| Home & Gardening | Home & Furniture | 200,000 | No (KI-01) |
| Sporting Goods | Sports & Fitness | 50,000 | No (KI-01, KI-02) |

If a category is not enabled, `categories.resolve` raises `ValueError`. The message lists the enabled categories.

### 6.2 Field policy

The `source` key in the field dictionary sets the tier of each field. The prompt tells the model:

- **Mandatory:** never null.
- **AI-enriched:** never null.
- **Optional:** null allowed. An optional field without a hint is not in the output (for example `additional_images`).

The 8 common mandatory fields in every category are: `product_name`, `brand`, `category_raw`, `product_type`, `sub_category_raw`, `price`, `seo_keywords`, `description_raw`.

| Category | Mandatory (beyond the 8 common fields) | AI-enriched | Optional |
|---|---|---|---|
| Electronics | size, weight_volume, country_of_origin, ean_barcode, certifications, compatibility, connectivity, dimensions_lwh, mpn, voltage_power, warranty | colour_raw, material_fabric, occasion_use_case, target_age_group, fit_type | gender, care_instructions |
| FMCG | size, weight_volume, country_of_origin, ean_barcode, allergens, certifications, ingredients, shelf_life_expiry | target_age_group | colour_raw, dimensions_lwh, mpn, warranty |
| Apparel | size | care_instructions, colour_raw, fit_type, gender, material_fabric, occasion_use_case, season_climate, target_age_group | country_of_origin, ean_barcode, weight_volume |
| Home & Furniture | size, dimensions_lwh, voltage_power, warranty | colour_raw, material_fabric, occasion_use_case | care_instructions, country_of_origin, ean_barcode, weight_volume |
| Sports & Fitness | size, weight_volume | fit_type, gender, material_fabric, occasion_use_case, target_age_group | colour_raw, season_climate, care_instructions, country_of_origin, ean_barcode, certifications, dimensions_lwh, mpn, warranty |

**Never proposed.** These fields are not in `AI_WRITABLE`. The model can return them, but the tool drops them:

| Field | Reason in code |
|---|---|
| `price` | Not in the writable set. |
| `ean_barcode`, `mpn` | Identity fields must come from the supplier. |
| `compatibility`, `dimensions_lwh` | Must come from the supplier. |
| `ingredients`, `allergens`, `nutritional_info` | Safety and regulatory fields must come from the supplier. |

> **Caution:** Two conflicts follow from these two tables.
> - The prompt marks some dropped fields as "never null" (for example `price`, `ean_barcode`, `mpn`, `ingredients`). The model must invent a value that the tool then discards (KI-10).
> - Some fields that are often legal declarations stay AI-writable and "never null", for example `certifications`, `country_of_origin` and `shelf_life_expiry` (KI-07).

Because `price` is never proposed, the Odoo module never receives a `price` change. The `price` branch in `action_ai_accept` is not reached in normal use.

### 6.3 Interpretation and review gate (`interpret`)

1. **Filter.** The tool keeps an attribute only if it is in the category list and in `AI_WRITABLE`, and its value is not `null`, empty or `"null"`.
2. **PII clean-up.** If `has_pii` is true, `clean_fields` values replace the proposed values (for `AI_WRITABLE` fields only).
3. **Status.** `conflict` if the `conflicts` list is not empty. Else `enriched`.
4. **Review gate.** `needs_review` is true if one or more of these conditions is true:
   - The status is `conflict`.
   - `has_pii` is true.
   - `has_price_anomaly` is true.
   - The confidence is missing or not a number.
   - The confidence is less than 70 (`AUTO_APPROVE_CONFIDENCE`).
5. **Changes.** The tool compares each proposed value with the prompt input (§6.4).

### 6.4 Change detection

- The tool lists a field in `changes` only if `before` and `after` differ after trim and lower-case.
- A row is a conflict (`conflict: true`) only if the model lists the field in `conflicts` as an item with a `field` key, for example `{"field": "colour_raw", ...}`. The prompt does not define this item format (KI-05).
- The `before` value is the value in the prompt input. It can be a native value or an earlier `ai_*` value (§6.8).

### 6.5 Acceptance mapping (`action_ai_accept`)

For each ticked row with a non-empty value:

| AI field | Native target | Rule |
|---|---|---|
| `product_name` | `name` | Direct copy. |
| `description_raw` | `description_sale` | Direct copy. |
| `price` | `list_price` | The first number in the text. If there is no number, the value is not applied and a note is shown. |
| `category_raw` | `categ_id` | Case-insensitive exact match on `product.category.name`. If there is no match, the value is not applied and a note is shown. |
| All other fields | `description_sale` | A line "Label: value" in a block between `--- Specifications (AI) ---` and `--- end specifications ---`. A new block replaces an old block. |

If a value is not applied, the other values are still applied and the state still changes to `accepted`.

### 6.6 Proposal persistence (`save_proposal`)

`save_proposal` writes these values to `product.template` in one XML-RPC `write`. It never writes a native field.

| Field | Value |
|---|---|
| `ai_<attribute>` | One per proposed attribute. Attributes that the model did not propose keep their old value. |
| `ai_enrichment_category` | The request category. |
| `ai_enrichment_state` | `pending_review` if `needs_review` is true, else `auto_approved`. |
| `ai_enrichment_confidence` | The confidence, or `0.0` if the model gave none. |
| `ai_enrichment_remark` | The conflict summary if conflicts exist, else the quality remark. |
| `ai_enrichment_changes` | The `changes` list as JSON. It replaces the old list. |
| `ai_enriched_at` | Current UTC time. |

### 6.7 State model

```
 (empty) ──enrich──► pending_review ──Accept AI──► accepted
                 │                  └─Reject AI──► rejected
                 └─► auto_approved

 Any state ──enrich again──► pending_review or auto_approved
```

| State | Set by | Meaning |
|---|---|---|
| empty | — | Not enriched. |
| `pending_review` | MCP tool | A reviewer must decide. |
| `auto_approved` | MCP tool | The result met all auto-approval rules. The proposal stays in `ai_*` fields only. |
| `accepted` | Reviewer | Ticked values were written to native fields. |
| `rejected` | Reviewer | No native field changed. The `ai_*` values stay. |

> **Note:** Accept and Reject apply only to `pending_review`. No action applies an `auto_approved` proposal to native fields (KI-08).

### 6.8 Prompt input (`build_product`)

| Odoo source | Attribute |
|---|---|
| `name` | `product_name` |
| `default_code` (else the template id) | `sku_id` |
| `barcode` | `ean_barcode` |
| `list_price` | `price` |
| `description_sale` | `description_raw` |
| `weight` | `weight_volume` as "`<weight>` kg" |
| `categ_id` (last path segment) | `category_raw` |
| `ai_<attribute>` (if not empty) | `<attribute>`. This overrides the native value. |

The tool drops empty values. Because of the last rule, a new enrichment treats the earlier proposal as stored data, whatever its state. The `before` values in `changes` then show the earlier AI values (KI-09).

### 6.9 File path rules

- The file path checks `parent_category` against the enabled list during planning. The match is exact and case-sensitive.
- Duplicate SKUs in one file: the first row wins. The tool skips the others.
- The prompt uses the first row of each group only. Data in the other rows of the group does not reach the model.
- Variant colour and size from the file win over the image.
- If several SKUs map to one template, only the first SKU's proposal is saved (`shared_template`).

---

## 7. Interfaces and data

### 7.1 Odoo model `product.template` (inherited)

**Control fields** (all `copy=False`):

| Field | Type | Values / notes |
|---|---|---|
| `ai_enrichment_category` | Selection | `Electronics`, `FMCG` |
| `ai_enrichment_state` | Selection | `pending_review`, `auto_approved`, `accepted`, `rejected` |
| `ai_enrichment_confidence` | Float | 0–100 |
| `ai_enrichment_remark` | Char | Conflict summary or quality remark |
| `ai_enrichment_changes` | Text | JSON list (§7.4) |
| `ai_enriched_at` | Datetime | UTC |

**Attribute fields** (all `copy=False`):

| Type | Fields |
|---|---|
| Char | `ai_product_name`, `ai_brand`, `ai_category_raw`, `ai_product_type`, `ai_sub_category_raw`, `ai_price`, `ai_size`, `ai_weight_volume`, `ai_country_of_origin`, `ai_ean_barcode`, `ai_connectivity`, `ai_dimensions_lwh`, `ai_mpn`, `ai_voltage_power`, `ai_warranty`, `ai_colour_raw`, `ai_occasion_use_case`, `ai_target_age_group`, `ai_fit_type`, `ai_gender`, `ai_shelf_life_expiry` |
| Text | `ai_seo_keywords`, `ai_description_raw`, `ai_certifications`, `ai_compatibility`, `ai_material_fabric`, `ai_care_instructions`, `ai_allergens`, `ai_ingredients` |

There is no `ai_season_climate` field (KI-02).

**Methods:**

| Method | Purpose |
|---|---|
| `action_ai_enrich` | Enrich one product, then reload. |
| `action_ai_enrich_bulk` | Enrich up to 20 products and show one notification. |
| `_ai_enrich_one` | Call `POST /enrich`. Map HTTP errors to `UserError`. |
| `_ai_selected_changes` | Return the ticked rows with a non-empty `after`. |
| `action_ai_accept` | Write ticked values to native fields. Set `accepted`. |
| `action_ai_reject` | Set `rejected`. |

### 7.2 Odoo model `product.enrichment.upload` (transient)

| Field | Type | Notes |
|---|---|---|
| `file` | Binary | `attachment=False`. Cleared after submit. |
| `filename` | Char | Must end with `.csv`. |
| `save` | Boolean | Default `True`. Sent as `save=true\|false`. |
| `state` | Selection | `upload`, `running`, `done` |
| `job_id` | Char | Job id from the Enrichment API. |
| `summary` | Html | Rendered job view (`sanitize=False`; `_render` HTML-escapes the values). |

Actions: `action_submit`, `action_refresh`, `action_open_review`.

### 7.3 Odoo settings (`res.config.settings`)

| Setting field | `ir.config_parameter` key | Notes |
|---|---|---|
| `prism_enrich_api_url` | `prism_product_enrichment.api_url` | Example: `http://172.27.133.80:8110` |
| `prism_enrich_api_token` | `prism_product_enrichment.api_token` | Must equal `ENRICH_API_TOKEN`. Password widget. |

Only `base.group_system` can see the settings block. The module reads the settings with `sudo()`.

### 7.4 Change row schema (`ai_enrichment_changes`)

```json
{"field": "colour_raw", "before": "Black", "after": "Midnight Black", "conflict": false}
```

| Key | Writer | Meaning |
|---|---|---|
| `field` | MCP tool | Attribute name (no `ai_` prefix). |
| `before` | MCP tool | The value in the prompt input. A native value or an earlier `ai_*` value (§6.8). |
| `after` | MCP tool, then reviewer | The proposed value. The reviewer can edit it. |
| `conflict` | MCP tool | `true` if the model listed this field in `conflicts` (§6.4). |
| `apply` | Reviewer (widget) | Optional. If absent, the row applies unless it is a conflict. |

### 7.5 MCP tool contracts

The `product_enrichment` agent can call only these three tools.

#### `list_enrichment_categories()`

- **Input:** none.
- **Output:** `{ "<category>": ["<attribute>", ...], ... }` for each enabled category. Attribute order: mandatory, then AI-enriched, then optional.

#### `enrich_product(product_id: int, category: str, save: bool = True)`

**Success output:**

```json
{
  "product_id": 42,
  "category": "Electronics",
  "usage": {"input_tokens": 0, "output_tokens": 0},
  "status": "enriched | conflict",
  "needs_review": true,
  "confidence": 82.0,
  "confidence_remark": "...",
  "remark": "...",
  "has_pii": false,
  "has_price_anomaly": false,
  "price_anomaly_remark": null,
  "conflicts": [],
  "attributes": {"brand": "Sony", "...": "..."},
  "changes": [{"field": "...", "before": "...", "after": "...", "conflict": false}],
  "saved": true
}
```

`saved` is present only when the save ran.

**Error output:** `{"status": "error", "error": "<message>"}`. Some errors also carry `product_id`.

#### `enrich_products(category: str, rows: list[dict], save: bool = True)`

**Input rules:**

- 1 to 50 rows.
- All rows have the same non-empty `image_url`.
- Every row is a dict with a `sku_id`.

**Row keys that the prompt uses:** `sku_id`, `product_name`, `image_url`, `description_raw`, `category_raw`, `product_type`, `colour_raw`, `size`.

**Success output:**

```json
{
  "usage": {"input_tokens": 0, "output_tokens": 0},
  "results": [
    {"sku_id": "SKU-1", "status": "enriched", "needs_review": false, "confidence": 85.0,
     "attributes": {}, "changes": [], "saved": "saved"}
  ]
}
```

Each result has the same keys as the `enrich_product` result, plus `sku_id` and `saved`. It does not have `product_id`, `category` or `usage`.

| `saved` value | Meaning |
|---|---|
| `saved` | The proposal was written to the product template. |
| `not_in_odoo` | No variant has this SKU as its internal reference. Nothing was written. |
| `shared_template` | An earlier SKU in the same call has the same template. The tool wrote that SKU's proposal only. |

If the image download or the model JSON fails, every row comes back as `{"sku_id": ..., "status": "error", "error": ...}`.

### 7.6 Enrichment API contract

| Method | Path | Auth | Request | Responses |
|---|---|---|---|---|
| GET | `/health` | None | — | 200 `{"status": "ok"}` |
| GET | `/categories` | Bearer | — | 200 category map; 401; 502 |
| POST | `/enrich` | Bearer | JSON `{"product_id": int > 0, "category": str}` | 200 tool result; 400 validation; 401; 422 tool error; 502 MCP failure |
| POST | `/enrich-file` | Bearer | Multipart: `file` (CSV), `save` (`true`/`false`, default `true`) | 202 job view; 400 file or limit error; 401; 502 set-up failure |
| GET | `/jobs/{job_id}` | Bearer | — | 200 job view; 401; 404 unknown job |

The Odoo module does not call `/categories`.

**Job view:**

```json
{
  "id": "a1b2c3d4e5f6",
  "state": "running | done",
  "rows": 120,
  "images_total": 40,
  "images_done": 12,
  "counts": {"enriched": 30, "conflict": 4, "error": 1},
  "needs_review": 20,
  "saved": {"saved": 25, "not_in_odoo": 8, "shared_template": 2},
  "tokens": {"input": 0, "output": 0},
  "skipped_count": 3,
  "skipped": [{"sku_id": "X", "reason": "Duplicate SKU in file"}],
  "errors": [{"sku_id": "Y", "error": "..."}],
  "seconds": 95
}
```

`skipped` and `errors` show the first 20 items only. The job keeps up to 100 errors.

### 7.7 CSV input schema

The file is UTF-8 (a BOM is allowed). It has one row per variant. Header names are not case-sensitive.

| Column | Required | Maps to | Use |
|---|---|---|---|
| `sku` | Yes | `sku_id` | Row key. Matched to `product.product.default_code`. |
| `parent_category` | Yes | `parent_category` | Selects the category. Must exactly match an enabled name. |
| `image_url` | Yes | `image_url` | Image to analyse. Rows are grouped by it. |
| `product` | No | `product_name` | Title. The model writes one if empty. |
| `description_plaintext` | No | `description_raw` | Prompt input. |
| `category` | No | `category_raw` | Prompt input. |
| `product_type` | No | `product_type` | Prompt input. |
| `colour` | No | `colour_raw` | Variant value. It wins over the image. |
| `size` | No | `size` | Variant value. It wins over the image. |
| `product_id`, `variant_id`, `variant_name`, `pack_size`, `flavour` | No | Same name | Passed through. Not shown to the model. |
| `slug`, `original_image` | No | — | Ignored. |

Cells that are empty, `NULL`, `NAN` or `NONE` (any case) are dropped.

### 7.8 Prompt and model call

**Prompt (`build_enrichment_prompt`).** The field dictionary drives all category content. The prompt has four sections:

1. **Role:** "You are a `<role>`." plus the category intro.
2. **Guidelines:** seven tasks.

   | Task | Content |
   |---|---|
   | 1 Observe and extract | Three tiers (§6.2). |
   | 2 Detect conflicts | Compare the image with stored values of `conflict_check_fields`. Title conflicts go to the summary only. |
   | 3 Quality remark | First matching rule: PRICE ANOMALY, MALFORMED, SPARSE, IMAGE INFERENCE, FOREIGN LANG, PII, MISSING, NORMAL. |
   | 4 PII detection | Scan `pii_scan_fields` for name, phone, email, 6-digit PIN. |
   | 5 Price anomaly | Flag a price above the category threshold, ≤ 0, or = 1. |
   | 6 Clean PII fields | Give clean values for fields that held PII. |
   | 7 Confidence | Integer 0–100, minimum 30, with a remark. |

3. **Few-shot examples:** from the dictionary, marked "do not copy".
4. **Output format:** "Return ONLY the JSON object" with the template from `prompt_base.build_json_template`.

**Model call (`vision.py`).**

| Setting | Value |
|---|---|
| Client | `langchain_openai.ChatOpenAI` |
| Provider | `LLM_PROVIDER`: `litellm` (default) or `openai` |
| Model | `LLM_MODEL` (OpenAI default `gpt-4.1`; required for LiteLLM) |
| Temperature | 0 |
| Timeout | 90 s per attempt |
| Client retries | 2 (`max_retries`) |
| Max output tokens | 1,500 |
| Image | Longest side 800 px, JPEG quality 85, RGB or greyscale |
| Message | One user message: image, then prompt text |

`parse_json` removes Markdown code fences and parses the reply.

**Model output keys.** One JSON object with a key for each category attribute, plus:

| Key | Type | Use in code |
|---|---|---|
| `<attribute>` | string or null | Proposed value. Only `AI_WRITABLE` attributes are kept. |
| `conflicts` | list | A non-empty list sets `status = "conflict"`. Items with a `field` key mark change rows as conflicts. |
| `conflict_summary` | string | Remark when conflicts exist. |
| `quality_remark` | string | Remark when no conflicts exist. |
| `has_pii` | bool | Forces review. Enables `clean_fields`. |
| `clean_fields` | object | PII-free values. Used only when `has_pii` is true. |
| `has_price_anomaly` | bool | Forces review. |
| `price_anomaly_remark` | string or null | Returned to the caller. |
| `confidence` | integer 0–100 | Review gate. |
| `confidence_remark` | string | Returned to the caller. |
| `suggested_price` | null | The prompt tells the model to set null. |
| `observed_colour`, `pii_types`, `has_conflicts` | string, list, bool | Asked for. Not used (KI-24). |

### 7.9 Usage log record (`logs/product_enrichment_usage.jsonl`)

One JSON line per model call:

| Key | Notes |
|---|---|
| `time` | ISO time, IST (Odoo stores UTC) |
| `kind` | `product` or `file` |
| `category` | Request category |
| `product_id` / `image_url`, `skus` | Product path / file path |
| `status` | `enriched`, `conflict`, `ok` or `error` |
| `error` | `unreadable_json` or the exception class name |
| `confidence`, `needs_review` | `needs_review` is a count on the file path |
| `saved`, `not_in_odoo` | File path only |
| `input_tokens`, `output_tokens` | From the model reply |
| `cost_usd` | `(input × ENRICH_PRICE_IN + output × ENRICH_PRICE_OUT) / 1,000,000` |
| `seconds` | Model call duration |

---

## 8. Non-functional requirements

### 8.1 Performance and limits

| Item | Value | Note |
|---|---|---|
| Single product: Odoo wait | 130 s | Worst-case model time is 3 × 90 s = 270 s (KI-03). |
| Bulk selection | ≤ 20 products, one after the other, in one Odoo request | KI-04 |
| File upload request | 120 s | The API returns 202 after it parses and plans. |
| Job status request | 30 s | |
| Image download (file path) | 30 s | |
| Model call | 90 s per attempt, 2 retries, 1,500 output tokens | KI-15 |
| Parallel groups per file job | 4 (`ENRICH_FILE_PARALLEL`) | |
| Rows per tool call | 50 | |
| Distinct images per file | 500 (`ENRICH_MAX_IMAGES`) | |
| Jobs kept in memory | 50 | The oldest finished jobs go first. Running jobs stay. |

### 8.2 Reliability

- The vision model client retries up to 2 times (LangChain `max_retries=2`). The code has no other automatic retry.
- To retry, the user runs the enrichment again. A new run replaces the change list and the state.
- The Enrichment API runs each file job as an `asyncio` task in its own process. An `asyncio.Semaphore` limits the groups in flight. The API keeps a reference to each task so that garbage collection does not stop it.
- Jobs live in a dict in memory. There is no queue broker and no persistence. A restart loses the job (HTTP 404). Proposals that were already saved stay in Odoo (KI-13).
- Each MCP call opens a new `MultiServerMCPClient` and lists the tools.

### 8.3 Security

| Area | Current state | Gap |
|---|---|---|
| Odoo → Enrichment API | Shared bearer token, 24 characters or more. Startup fails if shorter. | Plain HTTP in the example URL (KI-16). |
| Enrichment API → MCP | RS256 agent JWT. Tool grant check per call. Default life 30 days. | No expiry warning (KI-14). |
| MCP → Odoo | Dedicated integration user with API key. | — |
| MCP server transport | No TLS in development (`server.py`: "Add TLS before remote deployment."). | KI-16 |
| Image download | Any URL in the CSV. Follows redirects. | No allow-list (KI-06). |
| Odoo actions | Buttons and server actions have no extra group restriction. | KI-12 |
| Settings | Visible to `base.group_system` only. Token in a password widget. | — |

### 8.4 Privacy

- The prompt asks the model to scan `pii_scan_fields` for names, phone numbers, emails and 6-digit PIN codes.
- If the model reports PII, the tool replaces the affected values with `clean_fields` values and forces review.
- The code does not log image data, tokens or secrets.
- Product images and text go to the LLM gateway, and from there to the model provider it routes to. Confirm that this is acceptable for supplier data (V-05).

### 8.5 Cost

- Each model call records input and output tokens and an estimated cost (§7.9).
- The file path makes one call per group, not per row. A file with 120 rows and 40 distinct images makes 40 calls.
- The image is resized to 800 px to reduce input tokens.
- The cost estimate uses `ENRICH_PRICE_IN` and `ENRICH_PRICE_OUT` (default 0.10 and 0.50 USD per million tokens). Set them to the real rates of `LLM_MODEL` (KI-19).

### 8.6 Observability

| Output | Content |
|---|---|
| `logs/product_enrichment.log` | Readable log. Rotating, 10 MB × 5 files. IST time. Process id in each line. |
| `logs/product_enrichment_usage.jsonl` | One record per model call (§7.9). |
| Console | Same lines as the log file. |
| `retail.audit` logger (MCP server) | `ALLOWED` / `DENIED` per tool call. |

The MCP server and the Enrichment API write to the same files. If the log folder is not writable, logging continues on the console only.

### 8.7 Access permissions

| Actor | Permission needed | Source |
|---|---|---|
| Integration user (XML-RPC) | Read `product.template`, including `image_1920` and the `ai_*` fields | `odoo_client.read_product` |
| Integration user | Write `product.template` `ai_*` fields | `odoo_client.write_product` |
| Integration user | Read `product.product` (`default_code`, `product_tmpl_id`), archived included | `odoo_client.templates_by_sku` |
| Odoo internal user (`base.group_user`) | Full access to `product.enrichment.upload` | `security/ir.model.access.csv` |
| Odoo administrator (`base.group_system`) | See and edit the enrichment settings | `res_config_settings_views.xml` |
| Reviewer | Write `product.template` (standard product rights). Accept writes native fields as this user. | `action_ai_accept` |
| `product_enrichment` agent (MCP) | Only `list_enrichment_categories`, `enrich_product`, `enrich_products` | `config.TOOL_ACCESS` |

---

## 9. Error handling

### 9.1 Errors by layer

**Odoo module (`_ai_enrich_one`, upload wizard):**

| Condition | User message |
|---|---|
| API URL or token not set | "Product enrichment is not set up. Ask an administrator to configure it in Settings." |
| Product has no image | "Add a product image first; the AI analyses it." |
| Network error or timeout | "The enrichment service is unavailable right now." |
| HTTP 401 or 403 | "Product enrichment is misconfigured. Please tell an administrator." |
| Other non-200 (single) or ≥ 400 (upload) | The `error` text from the API, or a default message. |
| No file, wrong extension, file > 25 MB | A specific `UserError` before any API call. |
| Job unknown (HTTP 404) | "The enrichment service no longer knows this job (it may have restarted)…" |

**Enrichment API:**

| Condition | Result |
|---|---|
| Missing or wrong bearer token | HTTP 401 |
| `ENRICH_API_TOKEN` shorter than 24 characters | Startup fails (`RuntimeError`). |
| Bad JSON body, bad `product_id` or empty `category` | HTTP 400 |
| Tool returns `status: "error"` | HTTP 422 with the tool message |
| MCP call raises (server down, bad JWT, tool denied) | HTTP 502 "Enrichment is unavailable right now." The detail goes to the log. |
| CSV too large, not UTF-8, missing columns, no rows | HTTP 400 with the reason |
| More distinct images than `ENRICH_MAX_IMAGES` | HTTP 400 "Split the file." |

**MCP tools and core:**

| Condition | Result |
|---|---|
| Category not enabled | `{"status": "error", "error": "Category '<x>' is not enabled. Enabled: …"}` |
| Odoo credentials missing or `CHANGE_ME` | `OdooError` → error envelope |
| Odoo rejects login | "Odoo rejected the integration user's credentials" |
| XML-RPC fault | "Odoo error: <last line, max 300 characters>" |
| Odoo not reachable | "Odoo unreachable: <detail>" |
| Product not found | "Product <id> not found" |
| Product has no image | "Product has no image; add one so it can be analysed" |
| Model reply is not valid JSON | "The vision model returned an unreadable answer; try again". Logged as `unreadable_json`. |
| Other model or image error | "Enrichment failed: <ExceptionClass>". The stack trace goes to the log. |
| Row count not 1–50, mixed `image_url`, missing `sku_id` | Error envelope before any model call |
| Image download fails (file path) | Every row: "Image could not be loaded (<ExceptionClass>)" |

### 9.2 Partial results

| Case | Behaviour |
|---|---|
| Bulk selection, some products fail | Successful products keep their proposals. The notification lists up to 5 failures. |
| File job, one group fails | Every row in that group is an error. Other groups continue. |
| File job, more than 50 SKUs share one image | The first 50 are processed. The others are errors: "More than 50 SKUs share this image". |
| File job, SKU not in Odoo | The row is analysed. Nothing is saved (`not_in_odoo`). |
| File job, several SKUs map to one template | Only the first SKU's proposal is saved (`shared_template`). |
| File job, unexpected crash | The job adds "The job stopped unexpectedly" and changes to `done`. |
| Enrichment API restarts | The job is lost (404). Saved proposals stay in Odoo. |
| Model omits attributes | Only returned attributes are written. Old `ai_*` values for other attributes stay. |
| Acceptance: price not a number or category not found | That value is not applied. Other values are applied. The state changes to `accepted`. |
| Reject | The state changes to `rejected`. The `ai_*` values stay. |

---

## 10. Configuration and deployment

### 10.1 Environment variables

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `ENRICHMENT_CATEGORIES` | MCP server | `Electronics,FMCG,Apparel,Home & Gardening,Sporting Goods` | Comma list of enabled categories. |
| `ODOO_URL` | MCP server | empty | Odoo base URL for XML-RPC. |
| `ODOO_DB` | MCP server | empty | Odoo database name. |
| `ODOO_USER` | MCP server | empty | Integration user login. |
| `ODOO_API_KEY` | MCP server | empty | Integration user API key. |
| `LLM_PROVIDER` | MCP server | `litellm` | `litellm` or `openai`. |
| `LLM_MODEL` | MCP server | `gpt-4.1` (OpenAI only) | Vision model name. Required for LiteLLM. |
| `LITELLM_API_KEY` | MCP server | — | Required for LiteLLM. |
| `LITELLM_API_BASE` | MCP server | — | Required for LiteLLM. |
| `OPENAI_API_KEY` | MCP server | — | Required for OpenAI. |
| `MCP_HOST`, `MCP_PORT` | MCP server | `127.0.0.1`, `8000` | MCP listen address. |
| `JWT_ISSUER`, `JWT_AUDIENCE` | MCP server | `retail-mcp` | JWT claims check. |
| `JWT_PUBLIC_KEY_FILE`, `JWT_PRIVATE_KEY_FILE` | MCP server | `jwt_public.pem`, `jwt_private.pem` | RS256 key pair. |
| `ENRICH_API_TOKEN` | Enrichment API | — | Shared token for Odoo. Minimum 24 characters. |
| `ENRICH_API_HOST`, `ENRICH_API_PORT` | Enrichment API | `127.0.0.1`, `8110` | Listen address. Set the host so that the Odoo server can reach it. |
| `MCP_URL` | Enrichment API | `http://127.0.0.1:8000/mcp` | MCP endpoint. |
| `PRODUCT_ENRICH_TOKEN` | Enrichment API | — | Agent JWT for `product_enrichment`. |
| `ENRICH_FILE_PARALLEL` | Enrichment API | `4` | Groups in flight per file job. |
| `ENRICH_MAX_IMAGES` | Enrichment API | `500` | Maximum distinct images per file. |
| `ENRICH_PRICE_IN`, `ENRICH_PRICE_OUT` | Both | `0.10`, `0.50` | USD per million tokens, for the cost estimate. |

### 10.2 Fixed values in code

| Constant | Value | Location |
|---|---|---|
| `AUTO_APPROVE_CONFIDENCE` | 70 | `enrich.py` |
| `MAX_IMAGE_SIDE` | 800 px | `vision.py` |
| `IMAGE_TIMEOUT` | 30 s | `enrich.py` |
| `TOOL_MAX_ROWS` | 50 | `api.py`, `tools.py` |
| `MAX_JOBS` | 50 | `api.py` |
| `MAX_FILE_BYTES` / `MAX_FILE_MB` | 25 MB | `file_input.py`, upload wizard |
| `BULK_ENRICH_LIMIT` | 20 | `product_template.py` |
| `TIMEOUT` (single) | 130 s | `product_template.py` |
| `UPLOAD_TIMEOUT`, `STATUS_TIMEOUT` | 120 s, 30 s | upload wizard |

### 10.3 Set-up steps

1. Create the JWT key pair: `python -m mcp_server.common.auth keys`.
2. Issue the agent token: `python -m mcp_server.common.auth issue product_enrichment [--days N]`. The default life is 30 days. Set `PRODUCT_ENRICH_TOKEN`.
3. Create the Odoo integration user and an API key. Set `ODOO_URL`, `ODOO_DB`, `ODOO_USER`, `ODOO_API_KEY`.
4. Set `ENRICH_API_TOKEN` (24 characters or more).
5. Set `ENRICHMENT_CATEGORIES=Electronics` for the pilot (OD-01). Never list a category that Odoo cannot save (KI-01).
6. Start the MCP server: `python -m mcp_server.server`.
7. Start the Enrichment API as **one process**: `python -m mcp_server.product_enrichment.api` (KI-13).
8. Install the Odoo module `prism_product_enrichment`.
9. In Odoo **Settings › Product Enrichment**, set the API URL and the shared token.

> **Caution:** The agent token expires. After expiry, every call fails with HTTP 502 "Enrichment is unavailable right now." Issue a new token before expiry.

### 10.4 Network

- The Odoo server must reach the Enrichment API (default port 8110).
- The Enrichment API must reach the MCP server (default port 8000).
- The MCP server must reach Odoo XML-RPC, the LLM gateway and the image hosts.
- Browsers must not reach the Enrichment API.

### 10.5 Dependencies

**Python (MCP side, `requirements.txt`):** `mcp` (includes FastMCP, Starlette and Uvicorn), `langchain-openai`, `langchain-mcp-adapters`, `httpx`, `pillow`, `pyyaml`, `python-dotenv`, `python-multipart`, `PyJWT[crypto]`.

**Odoo:**

| Item | Value |
|---|---|
| Odoo version | 17 (module version `17.0.1.0.0`) |
| Module dependencies | `product`, `sale` |
| Python library on the Odoo server | `requests` |
| Assets | `ai_changes_field.js` and `ai_changes_field.xml` in `web.assets_backend` |
| Licence | LGPL-3 |

**External services:** LiteLLM gateway or OpenAI (model call), Odoo XML-RPC (product read and write), image hosts in the CSV `image_url` column (file path).

---

## 11. Known issues and risks

Severity: **Blocker** (stops a core flow), **High** (data, safety or security risk), **Medium** (wrong or wasted work, operational risk), **Low** (clean-up).

| ID | Severity | Issue | Impact | Recommendation |
|---|---|---|---|---|
| KI-01 | Blocker | The MCP code enables 5 categories. The Odoo field `ai_enrichment_category` accepts only `Electronics` and `FMCG`. | Odoo rejects the write for the other 3. On the file path, the model call runs and costs tokens, then every save in the group fails. | Decided: Electronics-only pilot (OD-01, W-01). Before you add a category, extend the Odoo selection. |
| KI-02 | Blocker | Apparel and Sports & Fitness output `season_climate`. Odoo has no `ai_season_climate` field. | Odoo rejects the read (single path) and the write (both paths) for these categories. | Not in pilot scope (OD-01). Add the field before you turn on Apparel or Sporting Goods. |
| KI-03 | High | Odoo waits 130 s. One model attempt can take 90 s, and the client can retry 2 times (up to 270 s). | Odoo shows "unavailable" while the MCP tool later saves the proposal. The user may run it again and pay twice. | Make enrichment asynchronous, or fit the model budget inside the Odoo wait (OD-04). |
| KI-04 | High | When Odoo runs with workers, it stops a request after `limit_time_real` (Odoo default 120 s). The bulk action runs up to 20 model calls in one request. | Single requests near the limit and most bulk requests can be killed. Some proposals save, the user sees an error. | Check the live Odoo settings (V-02). Move bulk enrichment to a background job (OD-04). |
| KI-05 | High | The prompt does not define the item format of `conflicts`. Rows are marked as conflicts only for items with a `field` key. | If the model returns plain text items, conflict rows show as "Changed" and are ticked by default. On the file path, `colour_raw` and `size` conflicts are dropped. | Define the item format in the prompt JSON template. Validate it in `interpret`. |
| KI-06 | High | The file path downloads any URL in the CSV and follows redirects. There is no host allow-list. | A crafted CSV can make the MCP server fetch internal addresses (server-side request forgery). | Allow-list image hosts and block private, loopback and link-local addresses, also after redirects (OD-05). |
| KI-07 | High | `certifications`, `country_of_origin`, `shelf_life_expiry`, `warranty` and `voltage_power` are AI-writable. Several are "never null" in the prompt. | The model must state legal or safety facts that the image often does not show. This conflicts with goal G5. | Make them supplier-only, or always send them to review unticked (OD-03). |
| KI-08 | High | No action applies an `auto_approved` proposal. The default menu filter shows only `pending_review`. | Good proposals stay in `ai_*` fields and reviewers do not see them. Auto-approval has no business effect. | Decide what auto-approval means (OD-02). |
| KI-09 | Medium | The prompt input uses `ai_*` values in place of native values, whatever the state. A reject keeps the `ai_*` values. | A rejected or never-reviewed AI value is treated as stored supplier data on the next run. Conflicts are judged against it. `before` shows AI values. | Use `ai_*` values as input only when the state is `accepted` (OD-07). |
| KI-10 | Medium | The prompt marks `price`, `ean_barcode`, `mpn`, `compatibility`, `dimensions_lwh`, `ingredients`, `allergens` as "never null". The tool drops them. | Wasted output tokens. Pressure on the model to guess, which can lower the quality of the other values. | Remove these fields from the output template, or make them optional. Keep them as conflict-check input only. |
| KI-11 | Medium | The acceptance code calls `.strip()` on each `after` value. The code does not convert non-string values. | A number, list or object from the model makes acceptance fail. | Convert values to strings in `interpret` before save. |
| KI-12 | Medium | Enrich buttons, server actions and the upload wizard have no group restriction. The integration user writes the `ai_*` fields. | Any internal user who can open a product can start paid model calls and change `ai_*` fields, without product write rights. | Add an enrichment group and a reviewer group (OD-06). |
| KI-13 | Medium | File jobs live in memory in one process. | A restart loses job progress. With more than one API worker, `GET /jobs/{id}` can reach the wrong process and return 404. | Run the API as one process. Persist jobs if file jobs must survive restarts. |
| KI-14 | Medium | The agent token expires (default 30 days). Nothing warns before expiry. | All enrichment fails with HTTP 502 on expiry day. | Monitor the expiry date. Add a token check to `/health` or to start-up. |
| KI-15 | Medium | Max output tokens is 1,500. The output has up to 30 fields, descriptions, SEO keywords, clean fields and conflicts. | A long reply can be cut off. The JSON then fails as `unreadable_json`. | Check the `unreadable_json` rate in the usage log (V-04). Raise the limit or shorten the template. |
| KI-16 | Medium | The MCP server has no TLS in development. The example Enrichment API URL is plain HTTP. | Tokens and product data cross the network in clear text. | Use TLS, or keep all three services on a private network segment. |
| KI-17 | Medium | `ai_*` fields are on the template. The file path uses the first row of each group for the prompt, and saves only the first SKU per template. | Per-variant values and data in other rows of a group do not reach Odoo. | Decide the variant policy (OD-08). |
| KI-18 | Low | The auto-approval threshold is 70. The Odoo filter "AI confidence below 90" uses 90. The prompt minimum is 30. | Reviewers see a different notion of "low confidence" than the code. | Use one threshold, or explain both in the UI (OD-09). |
| KI-19 | Low | Default prices are 0.10 / 0.50 USD per million tokens. The default OpenAI model is `gpt-4.1`. | The cost estimate can be much lower than the real cost. | Set `ENRICH_PRICE_IN` and `ENRICH_PRICE_OUT` to the rates of `LLM_MODEL`. |
| KI-20 | Low | `api.py` reads `MCP_URL` and `PRODUCT_ENRICH_TOKEN` directly. It does not use the `MCP_ENV` (`_DEV`/`_PROD`) selection that other clients use. | Environment switching is not the same as for other clients. | Use the shared selection. |
| KI-21 | Low | `test_odoo_module_has_a_column_for_every_category_field` reads `odoo_addons/prism_product_enrichment/…`. That folder is not in the source repository. | The test cannot pass. It would catch KI-02 if it ran. | Point the test at the real module path. |
| KI-22 | Low | `models/enrichment_apply_wizard.py` and `views/enrichment_apply_views.xml` exist but are not loaded. A nested folder `prism_product_enrichment/prism_product_enrichment/` holds an older copy. | Confusion during maintenance. | Remove the inactive code and the nested copy. |
| KI-23 | Low | The MULTI_PRICE rule reads `test_scenario`. Neither Odoo nor the CSV supplies that key. | The rule is never active. | Remove the rule or supply the key. |
| KI-24 | Low | The prompt asks for `observed_colour`, `pii_types` and `has_conflicts`. The code does not use them. | Wasted output tokens. | Remove them from the template, or use them. |

### 11.1 Items to verify

| ID | Check | Why |
|---|---|---|
| V-01 | Compare the `prism_odoo` import with `/opt/odoo17/custom-addons` on the live server. | This document uses the import. |
| V-02 | Read `workers` and `limit_time_real` in the live Odoo configuration. | KI-04 |
| V-03 | Find what `action_ai_accept` does when `description_raw` and specification rows are both ticked. Which value ends up in `description_sale`? | v1 does not say. Both write to the same field. |
| V-04 | Measure the share of `unreadable_json` errors in the usage log. | KI-15 |
| V-05 | Confirm that sending product images and text to the model provider is acceptable for supplier data. | §8.4 |

---

## 12. Decisions

Decisions OD-01 to OD-08 were made on 2026-12-03. OD-09 and OD-10 are still open. In each option list, the first option was the recommended one.

| ID | Question | Options | Decision | Related |
|---|---|---|---|---|
| OD-01 | Which categories go live in this release? | A. Electronics and FMCG only · B. All five (extend the Odoo selection, add `ai_season_climate`) · C. Electronics only, as a pilot | **C. Electronics only, as a pilot** | KI-01, KI-02 |
| OD-02 | What does `auto_approved` mean? | A. Ready to accept: show it in the review queue and allow bulk accept · B. Apply to native fields automatically · C. Remove the state | **A. Ready to accept** | KI-08 |
| OD-03 | May the AI propose compliance-relevant fields (certifications, country of origin, shelf life, warranty, voltage/power)? | A. No: supplier-only · B. Yes, but always unticked and in review · C. Keep as now | **A. Supplier-only** | KI-07 |
| OD-04 | How to handle long model calls? | A. Make single and bulk enrichment asynchronous · B. Fit the model budget inside the Odoo wait · C. Raise the Odoo timeout and worker limits | **A. Asynchronous** | KI-03, KI-04 |
| OD-05 | Which image URLs may the file path download? | A. Host allow-list, plus a block on private addresses · B. Block private addresses only · C. Accept the risk | **A. Allow-list and private-address block** | KI-06 |
| OD-06 | Who may enrich, and who may accept? | A. Two groups: enrichment users and reviewers · B. One group for both · C. Keep open to all internal users | **A. Two groups** | KI-12 |
| OD-07 | Which earlier AI values feed the next run? | A. Only values from `accepted` proposals · B. Clear `ai_*` values on reject · C. Keep as now | **A. Accepted values only** | KI-09 |
| OD-08 | How to treat variant-level values? | A. Template level only, and document it · B. Store AI fields on `product.product` · C. Merge variant values into the specification block | **A. Template level, documented** | KI-17 |
| OD-09 | Which confidence threshold do reviewers see? | A. One threshold for the gate and the filter · B. Raise auto-approval to 90 · C. Keep 70 and 90 | _Open_ | KI-18 |
| OD-10 | Which success metric is primary, and what is the target? | A. Acceptance rate · B. Fill gain · C. Reviewer time saved · D. Cost per product | _Open_ | §2.5 |

### 12.1 Work items from the decisions

| ID | From | Work |
|---|---|---|
| W-01 | OD-01 | Set `ENRICHMENT_CATEGORIES=Electronics`. Remove `FMCG` from the Odoo selection for the pilot, or accept that a product set to FMCG gets "Category 'FMCG' is not enabled" (HTTP 422). CSV rows with another `parent_category` are skipped with a reason. |
| W-02 | OD-02 | Let Accept and Reject act on `auto_approved` as well as `pending_review` (methods, form buttons, server actions). Add a "Ready to accept" filter. Show both states in the default review view. Keep conflict rows unticked. |
| W-03 | OD-03 | Remove `certifications`, `country_of_origin`, `shelf_life_expiry`, `warranty` and `voltage_power` from `AI_WRITABLE`. In the field dictionary, take them and the KI-10 fields out of the "never null" tiers. Keep them as conflict-check input. |
| W-04 | OD-04 | Run single and bulk enrichment as background jobs, like `/enrich-file`. Odoo shows the job and a **Refresh** button. Remove the 20-product loop inside one request. More work then depends on in-memory jobs, so review KI-13 (persistence) at the same time. |
| W-05 | OD-05 | Add a setting with the allowed image hosts. Resolve each host and block private, loopback and link-local addresses. Check again after each redirect. |
| W-06 | OD-06 | Add two Odoo groups: "Enrichment user" (enrich, upload) and "Enrichment reviewer" (accept, reject). Restrict the buttons, server actions, menu and `product.enrichment.upload` access. Check the group inside the methods too, not only in the views. |
| W-07 | OD-07 | In `build_product`, use `ai_*` values as input only when `ai_enrichment_state` is `accepted`. Read `ai_enrichment_state` together with the product. |
| W-08 | OD-08 | Keep `ai_*` fields on the template. Tell users in the upload wizard and the user guide: one proposal per template; variant colour and size from the file are not stored. |
| W-09 | KI-05 | Define the `conflicts` item format in the JSON template, with a `field` key. In `interpret`, if the status is `conflict` but no item names a field, untick all rows by default. |

---

## Appendix A. Changes from v1

| Change | Detail |
|---|---|
| New "At a glance" section | Summary, key numbers and release readiness on one page. |
| Users, goal status, success metrics | Added §2.2, status column in §2.3, measurable metrics in §2.5. |
| Numbered functional requirements | FR-01 to FR-22, each with a status and a reference. |
| One section for business rules | Categories, field policy, review gate, change detection, acceptance mapping, state model and input rules are now together in §6. |
| Grouped non-functional requirements | Performance, reliability, security, privacy, cost, observability, permissions. |
| Known issues | 11 → 24 items, each with severity, impact and recommendation. New: KI-04, KI-07, KI-09, KI-10, KI-12, KI-15, KI-19, KI-24. Raised from notes in v1: KI-13, KI-14, KI-16, KI-17, KI-18. |
| Decisions and checks | New §11.1 (V-01 to V-05), §12 (OD-01 to OD-10, 8 decided on 2026-12-03) and §12.1 (work items W-01 to W-09). |
| Source baseline | No longer says "this repository". The code is in a separate repository. |
