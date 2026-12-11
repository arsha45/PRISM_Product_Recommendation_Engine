"""Step 3 ``saleor-media`` (docs/specs/shop_load.md §5.2–5.3): download + upload images, colour images.

- Each URL is downloaded once into ``data/cache/images/<sha1(url)>.<ext>`` and uploaded with
  ``productMediaCreate`` (GraphQL multipart), in catalogue order (featured first).
- Private metadata ``prism.media`` = {source_url: media_id} is saved after **every** image
  (user decision 2026-12-08), so a crash never leads to duplicate uploads.
- A failed download or upload is retried (4 attempts, exponential backoff), then reported;
  the product keeps the images that worked and is retried on the next run.
- Images whose alt text ends with " in <colour>" are assigned to that colour's variants.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import requests

from src.clients.saleor_admin import SaleorAmbiguous, SaleorError
from src.shop_load.plan.model import Image, Plan, Product
from src.shop_load.saleor.read import media_map, read_women

logger = logging.getLogger(__name__)

M_MEDIA = """mutation MediaCreate($product: ID!, $image: Upload!, $alt: String) {
  productMediaCreate(input: {product: $product, image: $image, alt: $alt}) { media { id } errors { field message code } } }"""
M_PRIVATE = """mutation MediaMeta($id: ID!, $input: [MetadataInput!]!) { updatePrivateMetadata(id: $id, input: $input) {
  errors { field message code } } }"""
M_ASSIGN = """mutation VariantMedia($mediaId: ID!, $variantId: ID!) { variantMediaAssign(mediaId: $mediaId, variantId: $variantId) {
  errors { field message code } } }"""
Q_MEDIA = """query ProductMedia($id: ID!) { product(id: $id) { media { id } } }"""

EXT = {"image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}
CTYPE = {v: k for k, v in EXT.items()} | {"jpg": "image/jpeg"}
ATTEMPTS = 4


@dataclass
class Todo:
    uploads: list[Image] = field(default_factory=list)
    assigns: list[tuple[str, str]] = field(default_factory=list)  # (image url, variant id)


def todo_for(p: Product, node: dict) -> Todo:
    """PURE: what is missing for one product (uploads; colour assignments of known media)."""
    known = media_map(node)
    present = {m["id"] for m in node["media"]}
    known = {u: m for u, m in known.items() if m in present}
    t = Todo(uploads=[i for i in p.images if i.url not in known])
    variants = {v["sku"]: v for v in node["variants"]}
    for img in p.images:
        if not img.colour_slug:
            continue
        for v in p.variants:
            if v.colour_slug == img.colour_slug and v.sku in variants:
                mid = known.get(img.url)
                if mid is None or mid not in {m["id"] for m in variants[v.sku]["media"]}:
                    t.assigns.append((img.url, variants[v.sku]["id"]))
    return t


class Downloader:
    def __init__(self, cache: str | Path, sleep=time.sleep):
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.sleep = sleep
        self.local = threading.local()

    def get(self, url: str) -> tuple[bytes, str]:
        key = hashlib.sha1(url.encode()).hexdigest()
        for hit in self.cache.glob(key + ".*"):
            return hit.read_bytes(), hit.suffix[1:]
        session = getattr(self.local, "session", None) or requests.Session()
        self.local.session = session
        last = None
        for attempt in range(1, ATTEMPTS + 1):
            try:
                r = session.get(url, timeout=60)
                ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if r.status_code == 200 and ctype in EXT and r.content:
                    path = self.cache / f"{key}.{EXT[ctype]}"
                    tmp = path.with_suffix(".part")
                    tmp.write_bytes(r.content)
                    tmp.replace(path)
                    return r.content, EXT[ctype]
                last = f"HTTP {r.status_code} {ctype}"
            except requests.RequestException as exc:
                last = f"{type(exc).__name__}"
            if attempt < ATTEMPTS:
                self.sleep(2.0 * 2 ** (attempt - 1))
        raise RuntimeError(f"download failed after {ATTEMPTS} attempts ({last}): {url}")


def process_product(saleor, downloader: Downloader, p: Product, node: dict) -> dict:
    """Upload missing images and assign colour images for one product. Returns counts + errors."""
    out = {"uploaded": 0, "assigned": 0, "errors": []}
    known = {u: m for u, m in media_map(node).items() if m in {x["id"] for x in node["media"]}}
    media_ids = {m["id"] for m in node["media"]}
    for idx, img in enumerate(p.images):
        if img.url in known:
            continue
        try:
            content, ext = downloader.get(img.url)
        except RuntimeError as exc:
            out["errors"].append(str(exc))
            continue
        mid = None
        for attempt in range(1, ATTEMPTS + 1):
            try:
                r = saleor.upload(M_MEDIA, {"product": node["id"], "alt": img.alt}, "image",
                                  f"{p.handle}-{idx + 1}.{ext}", content, CTYPE.get(ext, "application/octet-stream"))
                res = r["productMediaCreate"]
                if res["errors"]:
                    out["errors"].append(f"{img.url}: {res['errors']}")
                    break
                mid = res["media"]["id"]
                break
            except SaleorAmbiguous:
                now = {m["id"] for m in saleor.execute(Q_MEDIA, {"id": node["id"]})["product"]["media"]}
                new = now - media_ids - set(known.values())
                if len(new) == 1:
                    mid = new.pop()
                    break
                if len(new) > 1:
                    out["errors"].append(f"{img.url}: ambiguous upload left {len(new)} unknown media; stopped")
                    return out
                if attempt < ATTEMPTS:
                    time.sleep(2.0 * 2 ** (attempt - 1))
            except SaleorError as exc:
                out["errors"].append(f"{img.url}: {exc}")
                break
        if mid is None:
            if not out["errors"] or img.url not in out["errors"][-1]:
                out["errors"].append(f"{img.url}: upload failed after {ATTEMPTS} attempts")
            continue
        known[img.url] = mid
        media_ids.add(mid)
        saleor.mutate(M_PRIVATE, {"id": node["id"], "input": [{"key": "prism.media", "value": json.dumps(known, sort_keys=True)}]},
                      "updatePrivateMetadata")
        out["uploaded"] += 1

    variants = {v["sku"]: v for v in node["variants"]}
    for img in p.images:
        mid = known.get(img.url)
        if not img.colour_slug or not mid:
            continue
        for v in p.variants:
            sv = variants.get(v.sku)
            if v.colour_slug != img.colour_slug or sv is None or mid in {m["id"] for m in sv["media"]}:
                continue
            try:
                saleor.mutate(M_ASSIGN, {"mediaId": mid, "variantId": sv["id"]}, "variantMediaAssign")
                out["assigned"] += 1
            except SaleorError as exc:
                out["errors"].append(f"{v.sku}: assign {img.url}: {exc}")
    return out


def check_media(plan: Plan, existing: dict[str, list[dict]], report) -> None:
    """§8 Images: media per product = image_urls; colour images assigned."""
    short, unassigned, missing = [], 0, []
    for p in plan.products:
        nodes = existing.get(p.product_id, [])
        if len(nodes) != 1:
            missing.append(p.handle)
            continue
        node = nodes[0]
        known = media_map(node)
        if len(node["media"]) != len(p.images) or any(i.url not in known for i in p.images):
            short.append(f"{p.handle} ({len(node['media'])}/{len(p.images)})")
        unassigned += len(todo_for(p, node).assigns)
    total = sum(len(p.images) for p in plan.products)
    report.check("images per product", not short and not missing,
                 f"{len(plan.products) - len(short) - len(missing)}/{len(plan.products)} products have all "
                 f"{total} images; short {short[:3]}; not in Saleor {missing[:3]}")
    colour = sum(1 for p in plan.products for i in p.images if i.colour_slug)
    report.check("colour images assigned", unassigned == 0,
                 f"{colour} colour images; variant assignments missing {unassigned}")


def run(ctx) -> None:
    saleor, plan, config, report = ctx.saleor, ctx.plan, ctx.config, ctx.report
    existing = read_women(saleor, config)
    work, absent = [], []
    for p in plan.products:
        nodes = existing.get(p.product_id, [])
        if len(nodes) != 1:
            absent.append(p.handle)
            continue
        t = todo_for(p, nodes[0])
        if t.uploads or t.assigns:
            work.append((p, nodes[0], t))
    uploads = sum(len(t.uploads) for _, _, t in work)
    assigns_known = sum(len(t.assigns) for _, _, t in work)
    report.count("products not in Saleor yet (run saleor-products first)", len(absent))
    report.count("products with work", len(work))
    report.count("images to upload", uploads)
    report.count("colour assignments pending (incl. after upload)", assigns_known)
    logger.info("media: %d products with work, %d images to upload; %d products not in Saleor",
                len(work), uploads, len(absent))
    if not ctx.apply:
        return
    if absent:
        report.problem(f"{len(absent)} selected products are not in Saleor: {absent[:5]}")

    downloader = Downloader(config["image_cache"])
    workers = ctx.args.workers or config["saleor"]["media_workers"]
    local = threading.local()

    def job(item):
        if not hasattr(local, "client"):
            local.client = saleor.clone()
        p, node, _ = item
        return p, process_product(local.client, downloader, p, node)

    up = asg = done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for fut in as_completed([pool.submit(job, w) for w in work]):
            try:
                p, res = fut.result()
            except Exception as exc:  # keep going; report at the end
                report.problem(f"media worker failed: {type(exc).__name__}: {exc}")
                continue
            up += res["uploaded"]
            asg += res["assigned"]
            for e in res["errors"]:
                report.problem(f"{p.handle}: {e}")
            done += 1
            if done % 25 == 0 or done == len(work):
                logger.info("  %d/%d products, %d images uploaded, %d colour assignments", done, len(work), up, asg)
    report.count("images uploaded", up)
    report.count("colour assignments made", asg)
    after = read_women(saleor, config)
    check_media(plan, after, report)
    pending = sum(1 for p in plan.products if len(after.get(p.product_id, [])) == 1
                  and (lambda t: t.uploads or t.assigns)(todo_for(p, after[p.product_id][0])))
    report.check("saleor-media idempotent", pending == 0, f"a re-run would touch {pending} products")
