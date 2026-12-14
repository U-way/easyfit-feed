#!/usr/bin/env python3
"""Build a Prom-compatible EasyFit XML feed with pricing and availability rules."""
from __future__ import annotations
import math
import os
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

SOURCE_URL = os.getenv("SOURCE_URL", "https://easyfit.com.ua/xml/easyfit-opt.xml")
OUTPUT_FILE = Path(os.getenv("OUTPUT_FILE", "easyfit.xml"))
EXCLUDED_CATEGORY_ID = "99999999"
FORCE_UNAVAILABLE_IDS = {
    "1764", "1767", "1765", "1766", "1763", "1450",
    "1772", "1770", "1768", "1771", "1769",
}


def money(value: str | None) -> float:
    if value is None:
        raise ValueError("Missing price")
    return float(value.replace(",", ".").strip())


def round_up_to_9(value: float) -> int:
    """Round upward to the next integer price ending in 9 (or keep exact x9)."""
    return int(math.ceil((value - 9) / 10.0) * 10 + 9)


def margin_for(wholesale: float) -> float:
    if wholesale <= 100:
        return 0.55
    if wholesale <= 150:
        return 0.50
    if wholesale <= 200:
        return 0.45
    return 0.38


def set_text(parent: ET.Element, tag: str, value: str) -> None:
    node = parent.find(tag)
    if node is None:
        node = ET.SubElement(parent, tag)
    node.text = value


def mark_unavailable(offer: ET.Element) -> None:
    offer.set("available", "false")
    if "available_retail" in offer.attrib:
        offer.set("available_retail", "false")
    set_text(offer, "available", "false")
    set_text(offer, "stock_quantity", "0")


def download_source() -> bytes:
    request = urllib.request.Request(SOURCE_URL, headers={"User-Agent": "EasyFitFeedBot/1.0"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def main() -> None:
    source = download_source()
    root = ET.fromstring(source)
    shop = root.find("shop")
    if shop is None:
        raise RuntimeError("Invalid supplier XML: <shop> not found")
    offers_node = shop.find("offers")
    if offers_node is None:
        raise RuntimeError("Invalid supplier XML: <offers> not found")

    # Remove the excluded category from both category dictionaries, when present.
    for categories_tag in ("categories", "categoriesUa"):
        categories = shop.find(categories_tag)
        if categories is not None:
            for category in list(categories):
                if category.get("id") == EXCLUDED_CATEGORY_ID:
                    categories.remove(category)

    kept = 0
    removed = 0
    forced_unavailable = 0
    equality_unavailable = 0
    for offer in list(offers_node):
        category_id = offer.findtext("categoryId", default="").strip()
        if category_id == EXCLUDED_CATEGORY_ID:
            offers_node.remove(offer)
            removed += 1
            continue

        wholesale_node = offer.find("price_opt")
        if wholesale_node is None or not (wholesale_node.text or "").strip():
            raise RuntimeError(f"Offer {offer.get('id')} has no price_opt")
        wholesale = money(wholesale_node.text)

        promo = round_up_to_9(wholesale / (1 - margin_for(wholesale)) + 35)
        regular = round_up_to_9(promo * 1.15 + 35)
        set_text(offer, "price", str(promo))
        set_text(offer, "oldprice", str(regular))

        offer_id = (offer.get("id") or "").strip()
        if offer_id in FORCE_UNAVAILABLE_IDS:
            mark_unavailable(offer)
            forced_unavailable += 1
        kept += 1

    # Correct comparison using the untouched source values: ElementTree nodes are modified
    # above, so perform it using the IDs and source XML data collected in a second pass below.
    # The actual equality rule is reapplied from the original source document.
    source_root = ET.fromstring(source)
    source_offers = source_root.find("shop/offers")
    original_prices = {}
    if source_offers is not None:
        for src_offer in source_offers:
            original_prices[src_offer.get("id", "")] = (
                src_offer.findtext("price_opt"), src_offer.findtext("price")
            )
    for offer in offers_node:
        offer_id = (offer.get("id") or "").strip()
        pair = original_prices.get(offer_id)
        if pair and pair[0] and pair[1] and math.isclose(money(pair[0]), money(pair[1]), abs_tol=0.000001):
            mark_unavailable(offer)
            equality_unavailable += 1

    # Prom feed header with a valid XML declaration and supplier DTD.
    body = ET.tostring(root, encoding="utf-8")
    header = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<!DOCTYPE yml_catalog SYSTEM "shops.dtd">\n'
    OUTPUT_FILE.write_bytes(header + body)

    # Validate the produced XML and report counts for CI logs.
    ET.parse(OUTPUT_FILE)
    print(f"Offers kept: {kept}; removed category {EXCLUDED_CATEGORY_ID}: {removed}")
    print(f"Forced unavailable IDs found: {forced_unavailable}; equal wholesale/retail IDs: {equality_unavailable}")
    print(f"Output: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
