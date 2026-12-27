import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse

from app.routers._ints import parse_int
from app.security_headers import file_headers
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app import clock
from app import uploads
from app.auth.deps import current_user_id
from app.auth.sessions import now_utc
from app.db import get_session
from app.inventory.consumption import BAC_BOTTLE_DAYS, LYOPHILIZED_SHELF_DAYS, apply_plan, plan_pen_conversion
from app.inventory import calibrate, supply_stock, symbols
from app.inventory.dose_check import oversized_doses
from app.inventory.gauge import vial_gauges
from app.inventory.symbol import symbol
from app.inventory.groups import group_items, lot_covering, lots, medium_of, single_rows, sort_use_first
from app.inventory.labels import labels_for_order
from app.inventory.runout import runs_out
from app.inventory.rules import FIELD_LABEL_OVERRIDES, field_label, optional_fields_for, required_fields_for
from app.inventory.vendors import resolve_vendor
from app.sharing import accepted_owner_ids, has_accepted_share
from app.models import (
    KIT_VIALS, ActiveVial, Category, ContactMethodType, DispensingMethod, DoseLog, DoseStatus, DoseUnit, InventoryItem, Medium, ProtocolItem, Route, SupplyType,
    Order, OrderItem, PaymentMethodType, PurchasingUnit, Sale, Share, ShareCategory, StorageLocation,
    User, Vendor, VendorContact, VendorPaymentMethod,
)
from app.templating import shortdate, templates
from app.vendors.access import may_edit_vendor
from app.vendors.resolve import resolve_contact_method_type, resolve_payment_method_type

router = APIRouter()

# Text fields on the add/edit form, in form order.
ITEM_FIELDS = ("name", "category", "count", "vial_size_mg", "vial_size_unit", "purchasing_unit", "medium",
              "volume_ml", "units_per_package", "storage", "low_stock_threshold", "ordered_as", "cost", "vendor", "notes", "local_seller", "is_active", "fiber_g_per_dose", "dosed_units", "syringe_units_per_ml", "syringe_barrel_ml")
ORDER_HEADER_FIELDS = ("order_date", "shipped_date", "tracking_site", "tracking_number", "vendor", "tax", "shipping")
ORDER_LINE_FIELDS = ("quantity", "cost", "lot_number", "expiration_date", "coa_vial_size_mg", "coa_purity_pct")
RECON_FIELDS = ("supply_type", "bac_priority", "bac_volume")      # what a Supply item is; how BAC water is ranked and how big its bottle is
FORM_FIELDS = tuple(dict.fromkeys(ITEM_FIELDS + ORDER_HEADER_FIELDS + ORDER_LINE_FIELDS + ("received_quantity",) + RECON_FIELDS))

_LINE_KEY = re.compile(r"^lines-(\d+)-(\w+)$")
_CONTACT_KEY = re.compile(r"^contacts-(\d+)-(\w+)$")


def _group_lines(form: dict[str, list[str]]) -> dict[int, dict[str, str]]:
    """Groups a New Order form's repeated 'lines-{i}-field' keys by index, mirroring
    app/protocols/forms.py's identical 'items-{i}-field' convention."""
    lines: dict[int, dict[str, str]] = {}
    for key, values in form.items():
        m = _LINE_KEY.match(key)
        if m:
            i, field = int(m.group(1)), m.group(2)
            lines.setdefault(i, {})[field] = values[0] if values else ""
    return dict(sorted(lines.items()))


def _group_contacts(form: dict[str, list[str]]) -> dict[int, dict[str, str]]:
    """Groups the New Order form's new-vendor 'contacts-{i}-field' keys by index -- the same
    convention as `_group_lines`, and as app/routers/vendors.py's `_read_edit_form` uses for the
    Vendor edit form's own contact rows."""
    contacts: dict[int, dict[str, str]] = {}
    for key, values in form.items():
        m = _CONTACT_KEY.match(key)
        if m:
            i, field = int(m.group(1)), m.group(2)
            contacts.setdefault(i, {})[field] = values[0] if values else ""
    return dict(sorted(contacts.items()))


_NEW_LINE_ITEM_FIELDS = ("mode", "item_id", "name", "category", "supply_type", "medium", "vial_size_mg",
                        "vial_size_unit", "volume_ml", "units_per_package", "purchasing_unit", "storage", "notes",
                        "ordered_as", "quantity", "cost", "lot_number", "expiration_date", "coa_vial_size_mg",
                        "coa_purity_pct")


# ---------------------------------------------------------------- form parsing

def _parse_positive_float(raw: str, field: str, label: str, errors: dict) -> float | None:
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        errors[field] = f"{label} must be a number."
        return None
    if value <= 0:
        errors[field] = f"{label} must be greater than 0."
    return value


def _parse_date(raw: str, field: str, errors: dict) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        errors[field] = "Enter a valid date."
        return None


def _parse_choice(enum_cls, raw: str, default, field: str, errors: dict):
    if not raw:
        return default
    try:
        return enum_cls(raw)
    except ValueError:
        errors[field] = "Pick an option from the list."
        return default


def _parse_money(raw: str, field: str, label: str, errors: dict) -> int | None:
    raw = raw.lstrip("$").replace(",", "")
    if not raw:
        return None
    try:
        cents = (Decimal(raw) * 100).quantize(Decimal("1"))
    except InvalidOperation:
        errors[field] = f"{label} must be a number, e.g. 45.99."
        return None
    if cents < 0:
        errors[field] = f"{label} can't be negative."
    return int(cents)


def _parse_item_fields(raw: dict[str, str], session: Session, uid: int, category: "Category",
                       *, is_create: bool = True) -> tuple[dict, dict]:
    """Parses the Details fields for an item of the given (already-resolved) category. Used by
    both create (with a freshly-parsed category) and update (with the item's existing, immutable
    category). `is_create=False` skips the medium-required-on-Medicine check, since a partial
    edit may legitimately omit it."""
    errors: dict[str, str] = {}
    values: dict = {"category": category}

    values["name"] = raw["name"]
    if not values["name"]:
        errors["name"] = "Item name is required."
    values["storage"] = _parse_choice(StorageLocation, raw["storage"], None, "storage", errors)
    if category == Category.BAC_WATER and values["storage"] is None:
        values["storage"] = StorageLocation.ROOM_TEMP         # BAC water is never refrigerated, even once opened
    values["notes"] = raw["notes"] or None
    values["local_seller"] = raw.get("local_seller") == "1"
    values["is_active"] = raw.get("is_active") == "1" and category == Category.MEDICINE and raw.get("medium", "") not in ("", Medium.LYOPHILIZED.value)     # powder vials go active by reconstituting
    values["fiber_g_per_dose"] = None
    raw_fiber = (raw.get("fiber_g_per_dose") or "").strip()
    if raw_fiber and category == Category.MEDICINE:
        try:
            values["fiber_g_per_dose"] = float(raw_fiber)
            if not 0 <= values["fiber_g_per_dose"] <= 100:
                raise ValueError
        except ValueError:
            values["fiber_g_per_dose"] = None
            errors["fiber_g_per_dose"] = "Fiber per dose is a number of grams from 0 to 100."
    values["supply_type"] = _parse_choice(SupplyType, raw.get("supply_type", ""), None, "supply_type", errors) if category == Category.SUPPLY else None
    values["bac_priority"] = None
    if category == Category.BAC_WATER and raw.get("bac_priority", ""):
        try:
            values["bac_priority"] = int(raw["bac_priority"])
            if not 1 <= values["bac_priority"] <= 4:
                errors["bac_priority"] = "Pick a priority from 1 to 4."
        except ValueError:
            errors["bac_priority"] = "Pick a priority from 1 to 4."

    # Blank means "use the app/user default" (None); an explicit "0" is a real threshold and must
    # round-trip as 0, never be coerced to None.
    raw_threshold = raw.get("low_stock_threshold", "")
    values["low_stock_threshold"] = None
    if raw_threshold:
        try:
            values["low_stock_threshold"] = int(raw_threshold)
            if values["low_stock_threshold"] < 0:
                errors["low_stock_threshold"] = "Low stock threshold can't be negative."
        except ValueError:
            errors["low_stock_threshold"] = "Low stock threshold must be a whole number."

    if category == Category.SUPPLY:
        try:
            values["count"] = int(raw["count"]) if raw["count"] else 1
            if values["count"] < 0:
                errors["count"] = "Count can't be negative."
        except ValueError:
            values["count"] = 1
            errors["count"] = "Count must be a whole number."
        values["cost_cents"] = _parse_money(raw["cost"], "cost", "Cost", errors)
        vendor = resolve_vendor(session, uid, raw["vendor"])
        values["vendor_id"] = vendor.id if vendor else None
        values["vendor"] = vendor.name if vendor else None
        values["medium"] = None
        values["vial_size_mg"] = None
        values["vial_size_unit"] = DoseUnit.MG
        values["purchasing_unit"] = PurchasingUnit.INDIVIDUAL
        is_syringe = values["supply_type"] == SupplyType.DOSING_SYRINGE            # a syringe says how many units make a mL on its barrel, and how big the barrel is
        values["syringe_units_per_ml"] = _parse_positive_float(raw.get("syringe_units_per_ml", ""), "syringe_units_per_ml", "Units per mL", errors) if is_syringe else None
        if values["syringe_units_per_ml"] is not None and values["syringe_units_per_ml"] > 1000:
            errors["syringe_units_per_ml"] = "Units per mL is at most 1000."
        values["volume_ml"] = _parse_positive_float(raw.get("syringe_barrel_ml", ""), "syringe_barrel_ml", "Barrel size", errors) if is_syringe else None
        values["units_per_package"] = None
        return values, errors

    # Medicine / BAC Water: count/cost/vendor are vestigial here (available_count is derived from
    # Orders); the item-level columns are simply not written to by these categories.
    values["count"] = 0
    values["cost_cents"] = None
    values["vendor_id"] = None
    values["vendor"] = None

    if category == Category.MEDICINE:
        values["medium"] = _parse_choice(Medium, raw["medium"], None, "medium", errors)
        if is_create and values["medium"] is None and "medium" not in errors:
            errors["medium"] = "Medium is required."
        values["vial_size_mg"] = _parse_positive_float(raw["vial_size_mg"], "vial_size_mg", "Amount", errors)
        values["vial_size_unit"] = _parse_choice(DoseUnit, raw["vial_size_unit"], DoseUnit.MG, "vial_size_unit", errors)
        values["purchasing_unit"] = _parse_choice(PurchasingUnit, raw.get("purchasing_unit", ""),
                                                   PurchasingUnit.INDIVIDUAL, "purchasing_unit", errors)
        values["volume_ml"] = _parse_positive_float(raw["volume_ml"], "volume_ml", "Volume", errors)
        values["units_per_package"] = None
        if raw["units_per_package"]:
            try:
                values["units_per_package"] = int(raw["units_per_package"])
                if values["units_per_package"] <= 0:
                    errors["units_per_package"] = "Units per package must be greater than 0."
            except ValueError:
                errors["units_per_package"] = "Units per package must be a whole number."
        if raw.get("dosed_units"):                                   # edit only: correct how many units' worth of doses were taken (drops, pills...)
            try:
                taken = float(raw.get("dosed_units"))
                if taken < 0:
                    errors["dosed_units"] = "Taken so far can't be below 0."
                else:
                    values["dosed_units"] = taken
            except ValueError:
                errors["dosed_units"] = "Taken so far must be a number."
        for field in required_fields_for(values["medium"]):
            if values.get(field) is None and field not in errors:
                errors[field] = f"{field_label(field, values['medium'])} is required for {values['medium'].value}."
    else:  # BAC_WATER
        values["medium"] = None
        values["vial_size_mg"] = None
        values["vial_size_unit"] = DoseUnit.MG
        values["purchasing_unit"] = PurchasingUnit.INDIVIDUAL
        values["volume_ml"] = _parse_positive_float(raw.get("bac_volume", ""), "bac_volume", "Bottle volume", errors)   # the bottle's size in mL
        values["units_per_package"] = None

    return values, errors


def _parse_order_header_fields(raw: dict[str, str], session: Session, uid: int, errors: dict) -> dict:
    """Parses the fields shared by every line in one order: dates, tracking, vendor, tax/shipping.
    No arrival_date here -- that's set only by check-in (see check_in_order)."""
    values: dict = {}
    values["order_date"] = _parse_date(raw["order_date"], "order_date", errors)
    if values["order_date"] is None and "order_date" not in errors:
        errors["order_date"] = "Order date is required."
    values["shipped_date"] = _parse_date(raw["shipped_date"], "shipped_date", errors)
    if (values["shipped_date"] and values["order_date"] and "order_date" not in errors
            and "shipped_date" not in errors and values["shipped_date"] < values["order_date"]):
        errors["shipped_date"] = "Shipped date can't be before the order date."

    values["tracking_site"] = raw["tracking_site"] or None
    if values["tracking_site"] and not values["tracking_site"].lower().startswith(("http://", "https://")):
        errors["tracking_site"] = "Tracking site must be a valid http(s) URL."
    values["tracking_number"] = raw["tracking_number"] or None

    vendor = resolve_vendor(session, uid, raw["vendor"])
    values["vendor_id"] = vendor.id if vendor else None
    values["vendor"] = vendor.name if vendor else None

    values["tax_cents"] = _parse_money(raw["tax"], "tax", "Tax", errors)
    values["shipping_cents"] = _parse_money(raw["shipping"], "shipping", "Shipping", errors)
    return values


def _parse_supply_line_item(line_raw: dict[str, str], prefix: str, errors: dict) -> dict:
    """A new supply (syringes, alcohol pads, pen needles) ordered on the New Order form: a name and what kind of supply it is (or None for things nothing uses up,
    such as gloves or a sharps container). Its count starts at 0 and
    goes up when the order is checked in (see app/inventory/supply_stock.py)."""
    name = line_raw["name"].strip()
    if not name:
        errors[f"{prefix}name"] = "Item name is required."
    kind = _parse_choice(SupplyType, line_raw["supply_type"], None, f"{prefix}supply_type", errors)       # blank is None: not used up by shots or reconstitution
    return {"category": Category.SUPPLY, "name": name, "supply_type": kind, "count": 0, "medium": None, "vial_size_mg": None, "vial_size_unit": DoseUnit.MG,
            "purchasing_unit": PurchasingUnit.INDIVIDUAL, "volume_ml": None, "units_per_package": None, "storage": None, "notes": None, "cost_cents": None,
            "vendor_id": None, "vendor": None, "bac_priority": None, "low_stock_threshold": None, "local_seller": False}


def _ordered_unit(posted: str, default, sold_in_vials: bool, field: str, errors: dict):
    """Vials or kits for one order line. Supplies, pills, drops and pens are never kits of vials."""
    unit = _parse_choice(PurchasingUnit, posted or "", default, field, errors)
    return unit if sold_in_vials else PurchasingUnit.INDIVIDUAL


def _as_ordered(line_values: dict, unit) -> dict:
    """The order line as stored. The form gives how many were ordered and the price of one; the line keeps its total, and its quantity in vials
    (stock is counted in vials everywhere, so 1 kit ordered = 10 vials to check in)."""
    quantity, price = line_values["quantity"], line_values["cost_cents"]
    return {**line_values, "ordered_as": unit,
            "quantity": quantity * KIT_VIALS if unit == PurchasingUnit.KIT_OF_10 else quantity,
            "cost_cents": None if price is None else price * quantity}


def _parse_order_line_fields(raw: dict[str, str], *, prefix: str = "") -> tuple[dict, dict]:
    """Parses one order line's own fields (quantity/cost/lot/expiration/COA numbers) -- the part
    that varies per item within an order, as opposed to _parse_order_header_fields' shared fields.
    `prefix` namespaces error keys for the New Order form's repeated lines (e.g. 'lines-0-')."""
    errors: dict[str, str] = {}
    values: dict = {}

    values["quantity"] = None
    try:
        if raw["quantity"]:
            values["quantity"] = int(raw["quantity"])
        if not values["quantity"] or values["quantity"] <= 0:
            errors[f"{prefix}quantity"] = "Quantity must be a whole number greater than 0."
    except ValueError:
        errors[f"{prefix}quantity"] = "Quantity must be a whole number."

    values["cost_cents"] = _parse_money(raw["cost"], f"{prefix}cost", "Cost", errors)
    values["lot_number"] = raw["lot_number"] or None
    values["expiration_date"] = _parse_date(raw["expiration_date"], f"{prefix}expiration_date", errors)
    values["coa_vial_size_mg"] = _parse_positive_float(
        raw["coa_vial_size_mg"], f"{prefix}coa_vial_size_mg", "Lab vial size", errors)
    values["coa_purity_pct"] = None
    purity = raw["coa_purity_pct"].rstrip("%").strip()
    if purity:
        try:
            values["coa_purity_pct"] = float(purity)
            if not 0 <= values["coa_purity_pct"] <= 100:
                errors[f"{prefix}coa_purity_pct"] = "Purity must be between 0 and 100%."
        except ValueError:
            errors[f"{prefix}coa_purity_pct"] = "Purity must be a number, e.g. 99.2."

    return values, errors


# ---------------------------------------------------------------- New Order: vendor branch (Task 5)

def _all_vendors(session: Session):
    return session.scalars(select(Vendor).order_by(Vendor.name.collate("NOCASE"))).all()


def _contact_method_types(session: Session):
    """Same query as app/routers/vendors.py's identically named helper -- small enough to keep
    local rather than import a private helper across routers."""
    return session.scalars(select(ContactMethodType).order_by(ContactMethodType.name.collate("NOCASE"))).all()


def _payment_method_types(session: Session):
    return session.scalars(select(PaymentMethodType).order_by(PaymentMethodType.name.collate("NOCASE"))).all()


def _vendor_price_list_map(session: Session) -> dict[int, dict]:
    """Every vendor that has a price list on file, keyed by id -- feeds the New Order dialog's
    JS-driven staleness prompt ("Price list from <date> still current?") once a vendor is picked
    from the dropdown."""
    vendors = session.scalars(
        select(Vendor).where((Vendor.price_list_filename.is_not(None)) | (Vendor.price_list_url.is_not(None)))
    ).all()
    return {
        v.id: {"updated_at": shortdate(v.price_list_updated_at) if v.price_list_updated_at else None}
        for v in vendors
    }


def _price_recall_map(session: Session, uid: int) -> dict[int, dict[str, float]]:
    """Most recent cost per (vendor, item name lowercased), scoped to order lines this user may
    see -- their own orders, plus orders belonging to anyone who granted them Inventory sharing.
    Same shared_owner_ids/InventoryItem.owner_id join shape as _visible_items/
    _visible_order_lines_for_vendor (Review Focus item 2): never a global cross-user price lookup.
    Feeds the New Order dialog's per-line price recall -- prefilling a line's cost from the last
    time this vendor was ordered from for an item of the same name, never a new stored price
    table."""
    shared_owner_ids = accepted_owner_ids(uid, ShareCategory.INVENTORY)
    rows = session.execute(
        select(Order.vendor_id, InventoryItem.name, OrderItem)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .join(InventoryItem, OrderItem.inventory_item_id == InventoryItem.id)
        .where(Order.vendor_id.is_not(None), OrderItem.cost_cents.is_not(None),
              (InventoryItem.owner_id == uid) | (InventoryItem.owner_id.in_(shared_owner_ids)))
        .order_by(Order.order_date.desc(), OrderItem.id.desc())
    ).all()
    result: dict[int, dict[str, float]] = {}
    for vendor_id, item_name, li in rows:
        by_name = result.setdefault(vendor_id, {})
        key = item_name.strip().lower() + ("|kit_of_10" if li.unit_kind == PurchasingUnit.KIT_OF_10 else "")
        if key not in by_name:  # first hit per (vendor, name) wins -- rows are already newest-first
            by_name[key] = li.unit_price_cents / 100
    return result


def _parse_new_order_header_fields(form: dict[str, list[str]], session: Session, uid: int,
                                   errors: dict) -> tuple[dict, bool, dict | None, dict | None]:
    """New Order's own header parsing -- deliberately separate from `_parse_order_header_fields`
    (still used, unchanged, by the single-item Add Order dialog on the item detail page). Handles
    the is_new_vendor branch: either an inline full vendor profile (name/website/supplier/
    contact_name/notes plus contact entries and payment methods, reusing Task 2's resolve helpers),
    or an existing vendor selected by id from a dropdown -- never a free-text vendor field.

    Returns (values, is_new_vendor, new_vendor_values-or-None, price_list_update-or-None). Nothing
    at all is written to the database here -- new_vendor_values carries the still-raw posted
    contact rows/payment type selections; resolving a "+ New type..." name to a (possibly newly
    created) ContactMethodType/PaymentMethodType row, and creating the Vendor/VendorContact/
    VendorPaymentMethod rows themselves, is deferred to the caller until after `errors` is
    confirmed empty (mirroring update_vendor's own identical deferral in app/routers/vendors.py,
    and this task's own Vendor-row version of the same rule -- Review Focus item 5)."""
    def one(f: str) -> str:
        return ((form.get(f) or [""])[0] or "").strip()

    values: dict = {}
    values["order_date"] = _parse_date(one("order_date"), "order_date", errors)
    if values["order_date"] is None and "order_date" not in errors:
        errors["order_date"] = "Order date is required."
    values["shipped_date"] = _parse_date(one("shipped_date"), "shipped_date", errors)
    if (values["shipped_date"] and values["order_date"] and "order_date" not in errors
            and "shipped_date" not in errors and values["shipped_date"] < values["order_date"]):
        errors["shipped_date"] = "Shipped date can't be before the order date."

    values["tracking_site"] = one("tracking_site") or None
    if values["tracking_site"] and not values["tracking_site"].lower().startswith(("http://", "https://")):
        errors["tracking_site"] = "Tracking site must be a valid http(s) URL."
    values["tracking_number"] = one("tracking_number") or None

    values["tax_cents"] = _parse_money(one("tax"), "tax", "Tax", errors)
    values["shipping_cents"] = _parse_money(one("shipping"), "shipping", "Shipping", errors)

    is_new_vendor = one("is_new_vendor") == "yes"
    new_vendor_values: dict | None = None
    price_list_update: dict | None = None

    if is_new_vendor:
        name = one("name")
        if not name:
            errors["name"] = "Vendor name is required."
        website = one("website")
        if website and not website.lower().startswith(("http://", "https://")):
            errors["website"] = "Website must be a valid http(s) URL."
        if name and "name" not in errors:
            clash = session.scalar(select(Vendor).where(Vendor.name == name))
            if clash is not None:
                errors["name"] = "A vendor with this name already exists -- select it from the list instead."

        new_vendor_values = {
            "name": name, "website": website or None,
            "supplier": one("supplier") or None,
            "contact_name": one("contact_name") or None,
            "notes": one("notes") or None,
            # Still raw/unresolved -- see _create_new_vendor below, called only once `errors` is
            # confirmed empty, so a "+ New type..." name never resolves (creating a global
            # ContactMethodType/PaymentMethodType row) for a submission that ends up 422ing anyway.
            "raw_contacts": _group_contacts(form),
            "raw_payment_type_ids": [v for v in (form.get("payment_type_ids") or []) if parse_int(v) is not None],
            "raw_new_payment_type": one("new_payment_type"),
        }
        values["vendor_id"] = None  # filled in by the caller once the Vendor row is created
        values["vendor"] = name or None
    else:
        vendor_id_raw = one("vendor_id")
        vendor = None
        if vendor_id_raw:
            if parse_int(vendor_id_raw) is not None:
                vendor = session.get(Vendor, parse_int(vendor_id_raw))
            if vendor is None:
                errors["vendor_id"] = "Select a vendor from the list."
        values["vendor_id"] = vendor.id if vendor else None
        values["vendor"] = vendor.name if vendor else None

        if vendor is not None and (vendor.price_list_filename or vendor.price_list_url):
            if one("price_list_current") == "no":
                replace_url = one("price_list_replace_url") or None
                if replace_url and not replace_url.lower().startswith(("http://", "https://")):
                    errors["price_list_replace_url"] = "Price list link must be a valid http(s) URL."
                price_list_update = {"vendor_id": vendor.id, "replace_url": replace_url}
                # "No, not current" with neither a replacement file nor URL supplied must not
                # silently no-op -- the caller only knows about price_list_file's own presence once
                # _read_new_order_form has run, so that half of this check is completed there.

    return values, is_new_vendor, new_vendor_values, price_list_update


def _create_new_vendor(session: Session, uid: int, new_vendor_values: dict) -> Vendor:
    """Creates the Vendor row (plus its VendorContact/VendorPaymentMethod rows) from
    `_parse_new_order_header_fields`'s still-raw new_vendor_values -- called by the caller only
    once `errors` is confirmed empty. Resolving a "+ New type..." name to a (possibly newly
    created) ContactMethodType/PaymentMethodType row happens here, not during parsing, for the
    same reason: never create a reusable global row for a submission that never actually saves."""
    vendor = Vendor(
        created_by_id=uid,
        name=new_vendor_values["name"],
        website=new_vendor_values["website"],
        supplier=new_vendor_values["supplier"],
        contact_name=new_vendor_values["contact_name"],
        notes=new_vendor_values["notes"],
    )
    session.add(vendor)
    session.flush()

    for row in new_vendor_values["raw_contacts"].values():
        value = row.get("value", "")
        if not value:
            continue
        method_type_id = row.get("method_type_id", "")
        new_method_name = row.get("new_method_type", "")
        method_type = None
        if method_type_id == "__new__" or (not method_type_id and new_method_name):
            method_type = resolve_contact_method_type(session, new_method_name)
        elif parse_int(method_type_id) is not None:
            method_type = session.get(ContactMethodType, parse_int(method_type_id))
        if method_type is None:
            continue
        vendor.contacts.append(VendorContact(method_type_id=method_type.id, value=value))

    payment_type_ids: set[int] = {
        int(v) for v in new_vendor_values["raw_payment_type_ids"]
        if session.get(PaymentMethodType, int(v)) is not None
    }
    new_payment_type_name = new_vendor_values["raw_new_payment_type"]
    if new_payment_type_name:
        new_type = resolve_payment_method_type(session, new_payment_type_name)
        if new_type is not None:
            payment_type_ids.add(new_type.id)
    for type_id in payment_type_ids:
        vendor.payment_methods.append(VendorPaymentMethod(method_type_id=type_id))

    return vendor


def _parse_sale_fields(raw: dict[str, str], prefix: str, label: str, max_quantity: int,
                       errors: dict) -> dict:
    """Parses one item's portion of a sale (quantity/price), keyed by `prefix` ('' for the item
    the Sold button lives on, 'bac_' for a bundled BAC Water portion). Errors are stored under the
    prefixed field name so the template highlights the right input."""
    values: dict = {}
    qty_field, price_field = f"{prefix}quantity", f"{prefix}price"

    values["quantity"] = None
    try:
        if raw[qty_field]:
            values["quantity"] = int(raw[qty_field])
        if not values["quantity"] or values["quantity"] <= 0:
            errors[qty_field] = f"{label} quantity must be a whole number greater than 0."
        elif values["quantity"] > max_quantity:
            errors[qty_field] = f"Only {max_quantity} available to sell."
    except ValueError:
        errors[qty_field] = f"{label} quantity must be a whole number."

    values["price_cents"] = _parse_money(raw[price_field], price_field, f"{label} price", errors)
    if values["price_cents"] is None and price_field not in errors:
        errors[price_field] = f"{label} price is required."

    return values


async def _read_sale_form(request: Request) -> dict[str, str]:
    form = await request.form()
    fields = ("sale_date", "quantity", "price", "include_bac_water", "bac_item_id", "bac_quantity", "bac_price")
    return {f: str(form.get(f) or "").strip() for f in fields}


def _form_values(item: InventoryItem) -> dict:
    """An item's Details values as the edit form expects them (all strings)."""
    def num(v):
        return "" if v is None else f"{v:g}"

    return {
        "id": item.id,
        "name": item.name,
        "category": item.category.value,
        "count": str(item.count),
        "vial_size_mg": num(item.vial_size_mg),
        "vial_size_unit": item.vial_size_unit.value,
        "purchasing_unit": item.purchasing_unit.value,
        "medium": item.medium.value if item.medium else "",
        "volume_ml": num(item.volume_ml),
        "dosed_units": num(round(item.dosed_units or 0.0, 4)),
        "supply_type": item.supply_type.value if item.supply_type else "",
        "bac_priority": "" if item.bac_priority is None else str(item.bac_priority),
        "bac_volume": num(item.volume_ml) if item.category == Category.BAC_WATER else "",
        "syringe_units_per_ml": num(item.syringe_units_per_ml),
        "syringe_barrel_ml": num(item.volume_ml) if item.category == Category.SUPPLY else "",
        "units_per_package": "" if item.units_per_package is None else str(item.units_per_package),
        "storage": item.storage.value if item.storage else "",
        "low_stock_threshold": "" if item.low_stock_threshold is None else str(item.low_stock_threshold),
        "cost": "" if item.cost is None else f"{item.cost:.2f}",
        "vendor": item.vendor or "",
        "notes": item.notes or "",
        "local_seller": "1" if item.local_seller else "",
        "is_active": "1" if item.is_active else "",
        "fiber_g_per_dose": "" if item.fiber_g_per_dose is None else f"{item.fiber_g_per_dose:g}",
    }


async def _read_form(request: Request) -> tuple[dict[str, str], UploadFile | None, bool]:
    """Returns (stripped text fields, uploaded COA or None, remove_coa checked)."""
    form = await request.form()
    raw = {f: str(form.get(f) or "").strip() for f in FORM_FIELDS}
    coa = form.get("coa")
    has_file = isinstance(coa, UploadFile) and bool(coa.filename)
    return raw, (coa if has_file else None), bool(form.get("remove_coa"))


def _own_item(session: Session, item_id: int, uid: int) -> InventoryItem | None:
    """The item if it belongs to this user; someone else's item is treated as not existing."""
    item = session.get(InventoryItem, item_id)
    return item if item is not None and item.owner_id == uid else None


def _own_items(session: Session, uid: int):
    return session.scalars(select(InventoryItem).where(InventoryItem.owner_id == uid)
                           .order_by(InventoryItem.name.collate("NOCASE"))).all()


def _visible_items(session: Session, uid: int):
    """This user's own items, plus items owned by anyone who granted them Inventory sharing."""
    shared_owner_ids = accepted_owner_ids(uid, ShareCategory.INVENTORY)
    items = session.scalars(
        select(InventoryItem)
        .where((InventoryItem.owner_id == uid) | (InventoryItem.owner_id.in_(shared_owner_ids)))
        .order_by(InventoryItem.name.collate("NOCASE"))
    ).all()
    other_owner_ids = {i.owner_id for i in items if i.owner_id != uid}
    owner_names = {}
    if other_owner_ids:
        owner_names = dict(session.execute(
            select(User.id, User.username).where(User.id.in_(other_owner_ids))).all())
    return items, owner_names


def _visible_item(session: Session, item_id: int, uid: int) -> InventoryItem | None:
    """The item if it's this user's own, or if its owner granted them Inventory sharing.
    Read access only -- never use this to authorize a mutating route."""
    item = session.get(InventoryItem, item_id)
    if item is None:
        return None
    if item.owner_id == uid:
        return item
    return item if has_accepted_share(session, item.owner_id, uid, ShareCategory.INVENTORY) else None


def _open_active_vials(session: Session, item_ids: list[int]) -> dict[int, ActiveVial]:
    """The earliest-discard-by open (non-discarded) ActiveVial per inventory_item_id, for the
    duplicate-vial warning check. Only one per item is shown even if more than one exists."""
    if not item_ids:
        return {}
    vials = session.scalars(
        select(ActiveVial).where(ActiveVial.inventory_item_id.in_(item_ids), ActiveVial.discarded_at.is_(None))
        .order_by(ActiveVial.discard_by)
    ).all()
    result: dict[int, ActiveVial] = {}
    for v in vials:
        result.setdefault(v.inventory_item_id, v)  # first (earliest discard_by) wins per item
    return result


def _visible_active_vials(session: Session, uid: int):
    """This user's own open Active Vials, plus open vials on items owned by anyone who granted
    them Inventory sharing -- the same grant, no new category."""
    shared_owner_ids = accepted_owner_ids(uid, ShareCategory.INVENTORY)
    vials = session.scalars(
        select(ActiveVial)
        .where(ActiveVial.discarded_at.is_(None),
              (ActiveVial.owner_id == uid) | (ActiveVial.owner_id.in_(shared_owner_ids)))
        .order_by(ActiveVial.discard_by)
    ).all()
    item_ids = {v.inventory_item_id for v in vials}
    items_by_id = {i.id: i for i in session.scalars(
        select(InventoryItem).where(InventoryItem.id.in_(item_ids)))} if item_ids else {}
    owner_ids = {v.owner_id for v in vials if v.owner_id != uid}
    owner_names = dict(session.execute(
        select(User.id, User.username).where(User.id.in_(owner_ids))).all()) if owner_ids else {}
    return vials, items_by_id, owner_names


def _bac_water_options(session: Session, uid: int) -> list[InventoryItem]:
    """The owner's BAC Water items that currently have stock, for the Sold dialog's bundle
    dropdown on a Medicine item's page."""
    items = session.scalars(
        select(InventoryItem).where(InventoryItem.owner_id == uid, InventoryItem.category == Category.BAC_WATER)
        .order_by(InventoryItem.name.collate("NOCASE"))
    ).all()
    return [i for i in items if i.available_count > 0]


def _arrived_quantity(item: InventoryItem) -> int:
    """Sum of received_quantity across this item's checked-in order lines -- the numerator
    available_count itself uses, exposed separately for the detail page's "Arrived" stat."""
    return sum((li.received_quantity or 0) for li in item.order_items if li.order.arrival_date is not None)


def _detail_context(session: Session, item: InventoryItem, uid: int) -> dict:
    """Template keys detail.html needs regardless of which route rendered it -- the GET route, or
    any of update_item/add_order/update_order/sell_item re-rendering it after a validation
    error."""
    return {
        "storage_locations": list(StorageLocation),
        "supply_types": list(SupplyType),
        "mediums": list(Medium),
        "dose_units": list(DoseUnit),
        "purchasing_units": list(PurchasingUnit),
        "medium_rules": {
            m.value: {
                "required": sorted(required_fields_for(m)), "optional": sorted(optional_fields_for(m)),
                "labels": {f: field_label(f, m) for f in ("vial_size_mg", "units_per_package")},
            }
            for m in Medium
        },
        "edit_data": _form_values(item),
        "bac_water_options": _bac_water_options(session, uid) if item.category == Category.MEDICINE else [],
        "today_iso": clock.today().isoformat(),
        "checkin_data": {
            li.order_id: [
                {"id": sib.id, "quantity": sib.quantity, "item_name": sib.inventory_item.name,
                 "item_id": sib.inventory_item_id, "lot_number": sib.lot_number or "",
                 "expiration_date": sib.expiration_date.isoformat() if sib.expiration_date else "",
                 "medium": sib.inventory_item.medium.value if sib.inventory_item.medium else "",
                 "is_medicine": sib.inventory_item.category == Category.MEDICINE}
                for sib in li.order.items
            ]
            for li in item.order_items if li.order.arrival_date is None
        },
    }


def _switch_lines(session: Session, uid: int) -> dict[int, list[dict]]:
    """For the Active Vials cards: the person's current protocol lines using each item that could switch to another form of the medicine."""
    from app.protocols import switching
    from app.routers.protocols import _protocol_query
    protocols = session.scalars(_protocol_query(uid)).all()
    inventory = list(session.scalars(select(InventoryItem).where(InventoryItem.owner_id == uid)))
    return switching.by_item(protocols, inventory, clock.today())


def _active_items(session: Session, uid: int, items: list[InventoryItem]) -> list[dict]:
    """The person's own medicines that are not powder vials and are marked active, each with its gauge, picture and lot."""
    from app.inventory.gauge import _lot_in_use, item_gauges
    from app.inventory.item_art import image_for, symbol_for, tile_spec
    mine = [i for i in items if i.owner_id == uid and i.is_active and i.category == Category.MEDICINE and i.medium != Medium.LYOPHILIZED]
    gauges = item_gauges(session, uid, mine, clock.today())
    return [{"item": i, "gauge": gauges[i.id], "image": image_for(i.medium), "lot": _lot_in_use(i)[0], "symbol": symbol_for(i.name), "tile": tile_spec(i.medium)} for i in mine]


def _render_list(request: Request, session: Session, *, form: dict | None = None, errors=None,
                 editing: InventoryItem | None = None, status_code: int = 200,
                 new_order_form: dict | None = None, new_order_errors=None,
                 new_order_line_groups: dict | None = None, new_order_contact_groups: dict | None = None,
                 calibrate_errors: dict | None = None, calibrate_ids=()):
    uid = request.state.user.id
    items, owner_names = _visible_items(session, uid)
    medicine_items = [i for i in items if i.category == Category.MEDICINE]
    sort = "name" if request.query_params.get("sort") == "name" else "use_first"
    if sort == "use_first":                         # nearest expiration first, then the oldest arrival; undated after dated, empty shelves last
        far = date.max
        medicine_items.sort(key=lambda i: (i.available_count <= 0, i.next_expiration is None, i.next_expiration or far,
                                           i.first_arrival or far, i.name.casefold()))
    bac_water_items = [i for i in items if i.category == Category.BAC_WATER]
    supply_items = [i for i in items if i.category == Category.SUPPLY]
    medicine_groups = group_items(medicine_items, per_item=True)   # one row per item, and every order line is its own item
    if sort == "use_first":
        medicine_groups = sort_use_first(medicine_groups)
    in_transit_lines = [
        (item, li) for item in medicine_items + bac_water_items + supply_items for li in item.order_items
        if li.order.arrival_date is None
    ]
    in_transit_by_order: dict[int, list] = {}
    for item, li in in_transit_lines:
        in_transit_by_order.setdefault(li.order_id, []).append((item, li))
    in_transit_groups = [{"order": lines[0][1].order, "lines": lines} for lines in in_transit_by_order.values()]
    own_lyo_ids = [i.id for i in medicine_items if i.owner_id == uid and i.medium == Medium.LYOPHILIZED]
    open_vials = _open_active_vials(session, own_lyo_ids)
    vials, vial_items, vial_owner_names = _visible_active_vials(session, uid)
    vial_gauge_map = vial_gauges(session, uid, vials, vial_items, clock.today())
    vial_lot_map = {v.id: (v.lot_number, False) if v.lot_number else (lot_covering(vial_items[v.inventory_item_id], max(1, (vial_items[v.inventory_item_id].reconstituted_count or 0) + (vial_items[v.inventory_item_id].sold_count or 0))), True)
                    for v in vials if v.inventory_item_id in vial_items}
    now = now_utc()
    expired_prompts = {
        v.id for v in vials
        if v.owner_id == uid and v.discard_by < clock.today()
        and (v.last_discard_prompt_at is None or now - v.last_discard_prompt_at > timedelta(hours=24))
    }
    run_outs = runs_out(session, uid, clock.today())
    label_vial = None
    if parse_int(request.query_params.get("labels", "")) is not None:            # just reconstituted: dates to write on the label
        candidate = session.get(ActiveVial, parse_int(request.query_params["labels"]))
        label_vial = candidate if candidate is not None and candidate.owner_id == uid else None
    return templates.TemplateResponse(
        request,
        "inventory/list.html",
        {
            "label_vial": label_vial,
            "run_outs": run_outs,
            "items": items,
            "medicine_items": medicine_items,
            "medicine_groups": medicine_groups,
            "bac_water_rows": single_rows(bac_water_items),
            "supply_rows": single_rows(supply_items),
            "sort": sort,
            "bac_water_items": bac_water_items,
            "supply_items": supply_items,
            "in_transit_groups": in_transit_groups,
            "viewer_id": uid,
            "pen_error": request.query_params.get("pen_error", "")[:300],
            "owner_names": owner_names,
            "open_vials": open_vials,
            "active_vials": vials, "vial_gauges": vial_gauge_map, "vial_lots": vial_lot_map,
            "active_items": _active_items(session, uid, items),
            "switch_lines": _switch_lines(session, uid),
            "routes": list(Route), "dose_units": list(DoseUnit),
            "calibrate_vials": calibrate.dialog_vials(session, uid, request.query_params.get("calibrate"), calibrate_ids), "calibrate_errors": calibrate_errors or {},
            "vial_symbols": _vial_symbols(session, vials, vial_items),
            "vial_items": vial_items,
            "vial_owner_names": vial_owner_names,
            "expired_prompts": expired_prompts,
            "today": clock.today(),
            "today_iso": clock.today().isoformat(),
            "edit_data": {i.id: _form_values(i) for i in items if i.owner_id == uid},
            "mediums": list(Medium),
            "dose_units": list(DoseUnit),
            "purchasing_units": list(PurchasingUnit),
            "storage_locations": list(StorageLocation),
            "supply_types": list(SupplyType),
            "medium_rules": {
                m.value: {
                    "required": sorted(required_fields_for(m)), "optional": sorted(optional_fields_for(m)),
                    "labels": {f: field_label(f, m) for f in ("vial_size_mg", "units_per_package")},
                }
                for m in Medium
            },
            "form": form,
            "errors": errors or {},
            "editing": editing,
            "new_order_form": new_order_form,
            "new_order_errors": new_order_errors or {},
            "new_order_line_groups": new_order_line_groups or {},
            "new_order_contact_groups": new_order_contact_groups or {},
            "vendors": _all_vendors(session),
            "contact_types": _contact_method_types(session),
            "payment_types": _payment_method_types(session),
            "vendor_price_list_map": _vendor_price_list_map(session),
            "price_recall_map": _price_recall_map(session, uid),
        },
        status_code=status_code,
    )


# ---------------------------------------------------------------- HTML routes

@router.get("/inventory")
def list_inventory(request: Request, session: Session = Depends(get_session)):
    return _render_list(request, session)


@router.post("/inventory/{item_id}/low-stock")
async def set_low_stock_level(item_id: int, request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """Set one item's own low-stock alert level (blank goes back to the person's default)."""
    item = session.get(InventoryItem, item_id)
    if item is None or item.owner_id != uid:
        raise HTTPException(404, "Inventory item not found")
    text = str((await request.form()).get("threshold") or "").strip()
    if text:
        if parse_int(text) is None or parse_int(text) > 100000:
            raise HTTPException(422, "The alert level must be a whole number, 0 or more.")
        item.low_stock_threshold = parse_int(text)
    else:
        item.low_stock_threshold = None
    session.commit()
    return RedirectResponse("/dashboard", status_code=303)


@router.get("/inventory/stock/{item_id}")
def stock_breakdown(item_id: int, request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """All the stock of one peptide in one medium: every line (vial size) and, under each, its lots soonest expiry first. Opened from the one-row-per-peptide list."""
    item = _visible_item(session, item_id, uid)
    if item is None:
        raise HTTPException(404, "Inventory item not found")
    siblings = session.scalars(select(InventoryItem).where(
        InventoryItem.owner_id == item.owner_id, InventoryItem.category == item.category,
        func.lower(InventoryItem.name) == item.name.lower())).all()
    group = group_items([s for s in siblings if medium_of(s) == medium_of(item)])[0]               # the same medium only: drops and vials are counted apart
    rows = [{"item": line, "lot": lot} for line in group.items for lot in lots(line)]
    rows.sort(key=lambda r: (r["lot"].expiration is None, r["lot"].expiration or date.max, r["lot"].arrival or date.max))      # soonest expiry first, across sizes
    on_the_way = [(line, li) for line in group.items for li in line.order_items if li.order.arrival_date is None]
    return templates.TemplateResponse(request, "inventory/group.html", {"group": group, "rows": rows, "on_the_way": on_the_way, "viewer_id": uid})


def _vial_symbols(session: Session, vials, vial_items) -> dict:
    """Each open vial's tile letters, from the stored symbols (handed out now for a name that has none, and kept)."""
    out = {v.id: symbols.symbol_for(session, vial_items[v.inventory_item_id].name) for v in vials if v.inventory_item_id in vial_items}
    session.commit()
    return out


@router.get("/inventory/{item_id}")
def item_detail(item_id: int, request: Request, session: Session = Depends(get_session),
                uid: int = Depends(current_user_id)):
    item = _visible_item(session, item_id, uid)
    if item is None:
        raise HTTPException(404, "Inventory item not found")
    arrived = _arrived_quantity(item)
    return templates.TemplateResponse(request, "inventory/detail.html", {
        "item": item,
        "is_owner": item.owner_id == uid,
        "arrived": arrived,
        "sorted_order_items": sorted(item.order_items, key=lambda li: (li.order.order_date, li.id), reverse=True),
        "big_doses": oversized_doses(session, uid, item) if item.owner_id == uid else [],
        **_detail_context(session, item, uid),
    })


@router.post("/inventory")
async def create_item(request: Request, session: Session = Depends(get_session),
                      uid: int = Depends(current_user_id)):
    raw, coa, _ = await _read_form(request)
    errors: dict[str, str] = {}
    category = _parse_choice(Category, raw["category"], Category.MEDICINE, "category", errors)
    values, item_errors = _parse_item_fields(raw, session, uid, category)
    errors.update(item_errors)

    order_header = {}
    order_line = {}
    if category != Category.SUPPLY:
        order_header = _parse_order_header_fields(raw, session, uid, errors)
        order_line, line_errors = _parse_order_line_fields(raw)
        errors.update(line_errors)

    coa_filename = None
    if not errors and coa and category != Category.SUPPLY:
        try:
            coa_filename = await uploads.save_coa(coa)
        except uploads.UploadError as e:
            errors["coa"] = str(e)

    if errors:
        return _render_list(request, session, form=raw, errors=errors, status_code=422)

    item = InventoryItem(**values, owner_id=uid)
    if category != Category.SUPPLY:
        order = Order(**order_header)
        session.add(order)
        unit = _ordered_unit(raw["purchasing_unit"], PurchasingUnit.INDIVIDUAL, item.sold_in_vials, "purchasing_unit", errors)
        item.purchasing_unit = unit
        li = OrderItem(**_as_ordered(order_line, unit), coa_filename=coa_filename)
        item.order_items.append(li)
        order.items.append(li)
    session.add(item)
    session.commit()
    return RedirectResponse("/inventory", status_code=303)


async def _read_new_order_form(
    request: Request,
) -> tuple[dict[str, list[str]], dict[int, UploadFile], UploadFile | None]:
    """Returns (text fields incl. repeated 'lines-*'/'contacts-*' keys, per-line COA uploads keyed
    by line index, and the header-level price-list replacement upload if any)."""
    form = await request.form()
    text_form: dict[str, list[str]] = {}
    coa_files: dict[int, UploadFile] = {}
    price_list_file: UploadFile | None = None
    for key in form.keys():
        m = _LINE_KEY.match(key)
        if m and m.group(2) == "coa":
            f = form.get(key)
            if isinstance(f, UploadFile) and f.filename:
                coa_files[int(m.group(1))] = f
            continue
        if key == "price_list_replace_file":
            f = form.get(key)
            if isinstance(f, UploadFile) and f.filename:
                price_list_file = f
            continue
        text_form[key] = [str(v) for v in form.getlist(key)]
    return text_form, coa_files, price_list_file


# Fields the New Order dialog's header re-renders as plain text on a validation error -- everything
# else (contacts, payment_type_ids, line groups) travels through its own JSON error blob instead,
# matching new_order_line_groups' existing convention.
_NEW_ORDER_HEADER_TEXT_FIELDS = (
    "order_date", "shipped_date", "tracking_site", "tracking_number", "tax", "shipping",
    "is_new_vendor", "vendor_id", "name", "website", "supplier", "contact_name", "notes",
    "new_payment_type", "price_list_current", "price_list_replace_url",
)


@router.post("/inventory/orders")
async def create_multi_item_order(request: Request, session: Session = Depends(get_session),
                                  uid: int = Depends(current_user_id)):
    form, coa_files, price_list_file = await _read_new_order_form(request)
    header_raw = {f: (form.get(f) or [""])[0] for f in _NEW_ORDER_HEADER_TEXT_FIELDS}
    header_raw["payment_type_ids"] = [v for v in (form.get("payment_type_ids") or []) if v]
    errors: dict[str, str] = {}
    header_values, is_new_vendor, new_vendor_values, price_list_update = \
        _parse_new_order_header_fields(form, session, uid, errors)
    contact_groups = _group_contacts(form)

    # "No, not current" with neither a replacement file nor URL supplied must not silently proceed
    # with the order saved against the OLD price list/date untouched -- surface it as a validation
    # error instead (Fix 4). Only checked once the URL itself passed its own http(s) validation
    # above, so this doesn't double up on that error.
    if (price_list_update is not None and not price_list_update["replace_url"] and price_list_file is None
            and "price_list_replace_url" not in errors):
        errors["price_list_replace_url"] = (
            "You said the price list isn't current -- provide a replacement file or link.")

    line_groups = _group_lines(form)
    if not line_groups:
        errors["lines"] = "Add at least one item."

    parsed_lines = []
    for i, raw_group in line_groups.items():
        line_raw = {f: raw_group.get(f, "") for f in _NEW_LINE_ITEM_FIELDS}
        prefix = f"lines-{i}-"
        line_errors: dict[str, str] = {}
        existing_item = None
        new_item_values = None

        if line_raw["mode"] == "existing":
            existing_item = None
            if parse_int(line_raw["item_id"]) is not None:
                existing_item = _own_item(session, parse_int(line_raw["item_id"]), uid)
            if existing_item is None:
                line_errors[f"{prefix}item_id"] = "Select an item you already track."
        else:
            category = _parse_choice(Category, line_raw["category"], Category.MEDICINE, f"{prefix}category", line_errors)
            if category == Category.SUPPLY:
                new_item_values = _parse_supply_line_item(line_raw, prefix, line_errors)
            else:
                new_item_values, item_errs = _parse_item_fields(line_raw, session, uid, category)
                for f, msg in item_errs.items():
                    line_errors[f"{prefix}{f}"] = msg

        line_values, line_val_errors = _parse_order_line_fields(line_raw, prefix=prefix)
        line_errors.update(line_val_errors)
        posted_unit = line_raw["ordered_as"] or line_raw["purchasing_unit"]
        _parse_choice(PurchasingUnit, posted_unit, None, f"{prefix}ordered_as", line_errors)

        errors.update(line_errors)
        parsed_lines.append({"index": i, "existing_item": existing_item,
                             "new_item_values": new_item_values, "line_values": line_values, "posted_unit": posted_unit})

    coa_filenames: dict[int, str | None] = {}
    if not errors:
        for line in parsed_lines:
            coa = coa_files.get(line["index"])
            if coa is not None:
                try:
                    coa_filenames[line["index"]] = await uploads.save_coa(coa)
                except uploads.UploadError as e:
                    errors[f"lines-{line['index']}-coa"] = str(e)
            else:
                coa_filenames[line["index"]] = None

    price_list_replace_filename = None
    if not errors and price_list_update is not None and price_list_file is not None:
        try:
            price_list_replace_filename = await uploads.save_price_list(price_list_file)
        except uploads.UploadError as e:
            errors["price_list_replace_file"] = str(e)

    if errors:
        return _render_list(request, session, new_order_form=header_raw, new_order_errors=errors,
                            new_order_line_groups=line_groups, new_order_contact_groups=contact_groups,
                            status_code=422)

    # Deferred writes below only run once validation has fully passed (mirroring the gate above and
    # every other route's own "if not errors:"/"if errors: return" pattern) -- a validation error
    # anywhere else in the form must never leave behind an orphaned new Vendor row (Review Focus
    # item 5).
    if is_new_vendor and new_vendor_values is not None:
        vendor = _create_new_vendor(session, uid, new_vendor_values)
        header_values["vendor_id"] = vendor.id
        header_values["vendor"] = vendor.name

    # The OLD file (if any) is held here and only actually deleted from disk after a successful
    # commit below (Fix 5) -- deleting it up front would leave the DB referencing a file that's
    # already gone from disk if something later in this same request fails before the commit lands.
    old_price_list_filename_to_delete: str | None = None
    if price_list_update is not None:
        vendor = session.get(Vendor, price_list_update["vendor_id"])
        # Touches only this ONE vendor's price-list fields -- never any other vendor's (this was
        # the exact class of bug a prior task's own fix round caught elsewhere in this feature).
        # A shared vendor's price list changes only by its creator or an admin (S-03).
        if (vendor is not None and (price_list_replace_filename or price_list_update["replace_url"])
                and may_edit_vendor(session, vendor, uid)):
            old_filename = vendor.price_list_filename
            if price_list_replace_filename:
                vendor.price_list_filename = price_list_replace_filename
                vendor.price_list_url = None
            else:
                vendor.price_list_url = price_list_update["replace_url"]
                vendor.price_list_filename = None
            if old_filename and old_filename != vendor.price_list_filename:
                old_price_list_filename_to_delete = old_filename
            vendor.price_list_updated_at = clock.today()

    order = Order(**header_values)
    session.add(order)
    # As in add_order: an already-persistent existing_item's not-yet-loaded order_items collection
    # triggers a premature autoflush on the first of these two appends -- before the *other* side
    # of the association is wired up in memory -- violating order_items' order_id/inventory_item_id
    # NOT NULL constraints. no_autoflush defers that flush until both sides are set, right before
    # the explicit commit below.
    with session.no_autoflush:
        for line in parsed_lines:
            item = line["existing_item"]
            if item is None:
                item = InventoryItem(**line["new_item_values"], owner_id=uid)
                session.add(item)
            else:
                item = _item_for_new_line(session, item)
            unit = _ordered_unit(line["posted_unit"], item.purchasing_unit or PurchasingUnit.INDIVIDUAL, item.sold_in_vials, "ordered_as", {})
            item.purchasing_unit = unit
            li = OrderItem(**_as_ordered(line["line_values"], unit), coa_filename=coa_filenames[line["index"]])
            item.order_items.append(li)
            order.items.append(li)
    session.commit()
    if old_price_list_filename_to_delete:
        uploads.delete_price_list(old_price_list_filename_to_delete)
    return RedirectResponse("/inventory", status_code=303)


def _rescale_taken(item: InventoryItem, values: dict) -> None:
    """"Taken so far" counts units of the item's Amount. Change the Amount and the same doses are a different share of a unit, so unless the edit
    typed its own Taken figure, rescale it to keep the amount already taken the same (452 mg of a 250 mg bottle is 0.18 of a 2,500 mg one)."""
    old_size, new_size = item.vial_size_mg, values.get("vial_size_mg")
    if not (old_size and new_size and item.dosed_units and new_size != old_size and values.get("vial_size_unit") == item.vial_size_unit
            and item.category == Category.MEDICINE and values.get("medium") != Medium.LYOPHILIZED):
        return
    typed = values.get("dosed_units")
    if typed is not None and abs(typed - item.dosed_units) > 1e-3 * max(item.dosed_units, 1.0):
        return                                                       # the person typed a Taken figure of their own: that one stands
    values["dosed_units"] = round(item.dosed_units * old_size / new_size, 6)


@router.post("/inventory/{item_id}")
async def update_item(item_id: int, request: Request, session: Session = Depends(get_session),
                      uid: int = Depends(current_user_id)):
    item = _own_item(session, item_id, uid)
    if item is None:
        raise HTTPException(404, "Inventory item not found")

    raw, coa, remove_coa = await _read_form(request)
    values, errors = _parse_item_fields(raw, session, uid, item.category, is_create=False)  # category is immutable

    if errors:
        arrived = _arrived_quantity(item)
        return templates.TemplateResponse(request, "inventory/detail.html", {
            "item": item, "is_owner": True, "arrived": arrived,
            "form": raw, "errors": errors, "editing": item,
            "sorted_order_items": sorted(item.order_items, key=lambda li: (li.order.order_date, li.id), reverse=True),
            **_detail_context(session, item, uid),
        }, status_code=422)

    _rescale_taken(item, values)
    for key, value in values.items():
        if key == "category":
            continue  # never reassigned after creation
        setattr(item, key, value)
    if item.fiber_g_per_dose:        # doses already taken from this item before its fiber amount was set count too; doses that already have an amount keep it
        session.execute(update(DoseLog).where(
            DoseLog.owner_id == uid, DoseLog.fiber_g.is_(None), DoseLog.status != DoseStatus.SKIPPED,
            DoseLog.protocol_item_id.in_(select(ProtocolItem.id).where(ProtocolItem.inventory_item_id == item.id))).values(fiber_g=item.fiber_g_per_dose))
    session.commit()
    return RedirectResponse("/inventory", status_code=303)


@router.post("/inventory/{item_id}/active")
async def set_item_active(item_id: int, request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    """Mark a medicine that is not a powder vial as in use (on the Active section) or not."""
    item = _own_item(session, item_id, uid)
    if item is None or item.category != Category.MEDICINE:
        raise HTTPException(404, "Inventory item not found")
    form = await request.form()
    item.is_active = bool(str(form.get("active") or "").strip()) and item.medium != Medium.LYOPHILIZED
    session.commit()
    return RedirectResponse("/inventory#active-vials", status_code=303)


@router.post("/inventory/{item_id}/delete")
def delete_item(item_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    item = _own_item(session, item_id, uid)
    if item is None:
        raise HTTPException(404, "Inventory item not found")
    # Deleting an item deletes every order line it has, so never while one of them is still on its way: that
    # shipment would silently lose the line. Check it in, or fix the order, first.
    if any(li.order.arrival_date is None for li in item.order_items):
        return RedirectResponse(f"/inventory/{item.id}?delete_blocked=1", status_code=303)
    order_ids = {li.order_id for li in item.order_items}
    for li in item.order_items:
        uploads.delete_coa(li.coa_filename)
    session.delete(item)
    session.flush()
    for order_id in order_ids:
        order = session.get(Order, order_id)
        if order is not None and not order.items:
            session.delete(order)
    session.commit()
    return RedirectResponse("/inventory", status_code=303)


def _own_order_item(session: Session, item_id: int, order_item_id: int, uid: int) -> OrderItem | None:
    item = _own_item(session, item_id, uid)
    if item is None:
        return None
    li = session.get(OrderItem, order_item_id)
    return li if li is not None and li.inventory_item_id == item.id else None


def _own_order_for_item(session: Session, item_id: int, order_id: int, uid: int) -> Order | None:
    """The Order if `item_id` is one of the caller's own items with a line in it -- check-in acts
    on every line in the order at once, not just this item's."""
    item = _own_item(session, item_id, uid)
    if item is None:
        return None
    order = session.get(Order, order_id)
    if order is None or not any(li.inventory_item_id == item.id for li in order.items):
        return None
    return order


def _parse_arrival_date(order_date: date, shipped_date: date | None, raw_value: str,
                        errors: dict) -> date | None:
    """Shared by check-in and the post-arrival edit form: an arrival date is always required once
    it's being set at all, and must fall between the order date and the shipped date (if any) and
    today, inclusive. Callers pass the order/shipped dates as they'll stand AFTER this request's own
    edits (check-in never edits them; the edit form validates against whatever it just parsed for
    them in the same submission, not stale pre-edit values)."""
    arrival_date = _parse_date(raw_value, "arrival_date", errors)
    if arrival_date is None and "arrival_date" not in errors:
        errors["arrival_date"] = "Arrival date is required."
    elif arrival_date and arrival_date > clock.today():
        errors["arrival_date"] = "Arrival date can't be in the future."
    elif arrival_date and shipped_date and arrival_date < shipped_date:
        errors["arrival_date"] = "Arrival date can't be before the shipped date."
    elif arrival_date and arrival_date < order_date:
        errors["arrival_date"] = "Arrival date can't be before the order date."
    return arrival_date


CHECKIN_LINE_FIELDS = ("received_quantity", "damaged_quantity", "received_note", "lot_number", "expiration_date", "medium")


def _parse_line_medium(li: OrderItem, raw_value: str, field: str, errors: dict) -> Medium | None:
    """The medium picked for one order line, or None to leave the line with its item. Medium belongs to the
    item, so a different medium means a different item: see _item_for_line_medium."""
    if not raw_value or li.inventory_item.category != Category.MEDICINE:
        return None
    try:
        medium = Medium(raw_value)
    except ValueError:
        errors[field] = "Pick an option from the list."
        return None
    item = li.inventory_item
    if medium == item.medium:
        return None
    if len(item.order_items) <= 1:                  # it changes this item, so the item must already have what that medium needs
        missing = [f for f in sorted(required_fields_for(medium)) if getattr(item, f, None) in (None, "")]
        if missing:
            errors[field] = (f"{item.name} needs {', '.join(field_label(f, medium) for f in missing)} "
                             f"before it can be {medium.value}: edit the item first.")
            return None
    return medium


_SPLIT_COPIED = ("name", "vial_size_mg", "vial_size_unit", "purchasing_unit", "volume_ml", "units_per_package",
                 "storage", "cost_cents", "vendor", "vendor_id", "notes", "local_seller", "category", "iu_per_mg",
                 "fiber_g_per_dose", "owner_id")


def _twin_item(session: Session, item: InventoryItem, medium: Medium | None = None) -> InventoryItem:
    """A fresh copy of `item` for one more order line: same details, nothing used, not active. Every order line
    is its own entry on the Inventory list (two bottles of B-12 drops and a kit of B-12 injections are three)."""
    twin = InventoryItem(medium=medium or item.medium, count=1, is_active=False,
                         **{f: getattr(item, f) for f in _SPLIT_COPIED})
    session.add(twin)
    session.flush()
    return twin


def _item_for_new_line(session: Session, item: InventoryItem) -> InventoryItem:
    """The item a new order line goes on: this one while it has no line yet, otherwise a copy of it (supplies count by item, so they keep one)."""
    if item.category == Category.SUPPLY or not item.order_items:
        return item
    return _twin_item(session, item)


def _item_for_line_medium(session: Session, li: OrderItem, medium: Medium) -> InventoryItem:
    """The item this line belongs to once it is `medium`. A line that is the only one on its item just changes that item's medium; one
    from an older item that still holds several lines is split off to a copy so the others are left exactly as they were."""
    item = li.inventory_item
    if len(item.order_items) <= 1:
        item.medium = medium
        return item
    return _twin_item(session, item, medium)


@router.post("/inventory/{item_id}/orders/{order_id}/check-in")
async def check_in_order(item_id: int, order_id: int, request: Request,
                         session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    order = _own_order_for_item(session, item_id, order_id, uid)
    if order is None:
        raise HTTPException(404, "Order not found")

    form = await request.form()
    raw = {"arrival_date": str(form.get("arrival_date") or "").strip()}
    for li in order.items:
        for prefix in CHECKIN_LINE_FIELDS:
            raw[f"{prefix}_{li.id}"] = str(form.get(f"{prefix}_{li.id}") or "").strip()

    errors: dict[str, str] = {}
    arrival_date = _parse_arrival_date(order.order_date, order.shipped_date, raw["arrival_date"], errors)

    received: dict[int, dict] = {}
    for li in order.items:
        field = f"received_quantity_{li.id}"
        raw_qty = raw[field]
        try:
            arrived = int(raw_qty) if raw_qty else li.quantity
        except ValueError:
            errors[field] = "Must be a whole number."
            continue
        if not 0 <= arrived <= li.quantity * 2:
            errors[field] = f"Must be between 0 and {li.quantity * 2} (double the {li.quantity} ordered)."
            continue
        note = raw[f"received_note_{li.id}"] or None
        if arrived > li.quantity and not note:
            errors[f"received_note_{li.id}"] = f"Say why you received more than the {li.quantity} ordered."
            continue
        damaged_field = f"damaged_quantity_{li.id}"
        try:
            damaged = int(raw[damaged_field]) if raw[damaged_field] else 0
        except ValueError:
            errors[damaged_field] = "Must be a whole number."
            continue
        if damaged < 0 or damaged > arrived:
            errors[damaged_field] = f"More damaged than arrived: pick 0 to {arrived}."
            continue
        before = len(errors)
        expiration = _parse_date(raw[f"expiration_date_{li.id}"], f"expiration_date_{li.id}", errors)
        medium = _parse_line_medium(li, raw[f"medium_{li.id}"], f"medium_{li.id}", errors)
        if len(errors) > before:
            continue
        received[li.id] = {"usable": arrived - damaged, "damaged": damaged, "note": note,
                           "lot": raw[f"lot_number_{li.id}"] or None, "expiration": expiration, "medium": medium}

    if errors:
        item = _own_item(session, item_id, uid)
        return templates.TemplateResponse(
            request, "inventory/detail.html",
            {"item": item, "is_owner": True, "checkin_errors": errors, "checkin_form": raw,
            "checkin_order": order,
            "arrived": _arrived_quantity(item),
            "sorted_order_items": sorted(item.order_items, key=lambda li: (li.order.order_date, li.id), reverse=True),
            **_detail_context(session, item, uid)},
            status_code=422)

    order.arrival_date = arrival_date
    for li in order.items:
        got = received[li.id]
        li.received_quantity = got["usable"]
        li.damaged_quantity = got["damaged"]
        li.received_note = got["note"]
        if got["lot"] is not None:
            li.lot_number = got["lot"]
        if got["expiration"] is not None:
            li.expiration_date = got["expiration"]
        if got["medium"] is not None:
            li.inventory_item = _item_for_line_medium(session, li, got["medium"])
        if li.expiration_date is None and li.inventory_item.category == Category.MEDICINE and li.inventory_item.medium == Medium.LYOPHILIZED:
            days = session.get(User, uid).lyophilized_shelf_days or LYOPHILIZED_SHELF_DAYS      # no date on the box: the user's default shelf life from check-in
            li.expiration_date = arrival_date + timedelta(days=days)
        supply_stock.sync(li)
    session.commit()
    back = f"/inventory/{item_id}"
    if session.get(User, uid).auto_print_labels and labels_for_order(order, uid):
        return RedirectResponse(f"/inventory/orders/{order.id}/labels?auto=1&next={quote(back)}", status_code=303)
    return RedirectResponse(back, status_code=303)


@router.post("/inventory/{item_id}/orders")
async def add_order(item_id: int, request: Request, session: Session = Depends(get_session),
                    uid: int = Depends(current_user_id)):
    item = _own_item(session, item_id, uid)
    if item is None or item.category == Category.SUPPLY:
        raise HTTPException(404, "Inventory item not found")

    raw, coa, _ = await _read_form(request)
    errors: dict[str, str] = {}
    header_values = _parse_order_header_fields(raw, session, uid, errors)
    line_values, line_errors = _parse_order_line_fields(raw)
    errors.update(line_errors)
    unit = _ordered_unit(raw["ordered_as"], item.purchasing_unit, item.sold_in_vials, "ordered_as", errors)

    coa_filename = None
    if not errors and coa:
        try:
            coa_filename = await uploads.save_coa(coa)
        except uploads.UploadError as e:
            errors["coa"] = str(e)

    if errors:
        return templates.TemplateResponse(
            request, "inventory/detail.html",
            {"item": item, "is_owner": True, "order_errors": errors, "order_form": raw,
            "arrived": _arrived_quantity(item),
            "sorted_order_items": sorted(item.order_items, key=lambda li: (li.order.order_date, li.id), reverse=True),
            **_detail_context(session, item, uid)},
            status_code=422)

    order = Order(**header_values)
    session.add(order)
    item = _item_for_new_line(session, item)
    item.purchasing_unit = unit
    li = OrderItem(**_as_ordered(line_values, unit), coa_filename=coa_filename)
    # item (unlike a freshly created item in create_item) is already persistent here, so the first
    # of these two appends that touches its not-yet-loaded order_items collection triggers a
    # premature autoflush -- before the *other* side of the association is wired up in memory --
    # violating order_items' order_id/inventory_item_id NOT NULL constraints. no_autoflush defers
    # that flush until both sides are set, right before the explicit commit below.
    with session.no_autoflush:
        item.order_items.append(li)
        order.items.append(li)
    session.commit()
    return RedirectResponse(f"/inventory/{item.id}", status_code=303)


@router.post("/inventory/{item_id}/sales")
async def sell_item(item_id: int, request: Request, session: Session = Depends(get_session),
                    uid: int = Depends(current_user_id)):
    item = _own_item(session, item_id, uid)
    if item is None or item.category == Category.SUPPLY:
        raise HTTPException(404, "Inventory item not found")

    raw = await _read_sale_form(request)
    errors: dict[str, str] = {}

    sale_date = _parse_date(raw["sale_date"], "sale_date", errors)
    if sale_date is None and "sale_date" not in errors:
        errors["sale_date"] = "Sale date is required."
    elif sale_date and sale_date > clock.today():
        errors["sale_date"] = "Sale date can't be in the future."

    main = _parse_sale_fields(raw, "", item.name, item.available_count, errors)

    bac_item = None
    bac_values = None
    include_bac_water = bool(raw["include_bac_water"]) and item.category == Category.MEDICINE
    if include_bac_water:
        bac_item = None
        if parse_int(raw["bac_item_id"]) is not None:
            try:
                bac_item = _own_item(session, parse_int(raw["bac_item_id"]), uid)
            except (ValueError, OverflowError):
                bac_item = None
        if bac_item is None or bac_item.category != Category.BAC_WATER:
            errors["bac_item_id"] = "Select a BAC Water item."
        else:
            bac_values = _parse_sale_fields(raw, "bac_", bac_item.name, bac_item.available_count, errors)

    if errors:
        return templates.TemplateResponse(
            request, "inventory/detail.html",
            {"item": item, "is_owner": True, "sale_errors": errors, "sale_form": raw,
            "arrived": _arrived_quantity(item),
            "sorted_order_items": sorted(item.order_items, key=lambda li: (li.order.order_date, li.id), reverse=True),
            **_detail_context(session, item, uid)},
            status_code=422)

    item.sales.append(Sale(quantity=main["quantity"], sale_date=sale_date, price_cents=main["price_cents"]))
    item.sold_count += main["quantity"]
    if bac_item is not None:
        bac_item.sales.append(Sale(quantity=bac_values["quantity"], sale_date=sale_date,
                                   price_cents=bac_values["price_cents"]))
        bac_item.sold_count += bac_values["quantity"]
    session.commit()
    return RedirectResponse(f"/inventory/{item_id}", status_code=303)


@router.post("/inventory/{item_id}/orders/{order_item_id}")
async def update_order(item_id: int, order_item_id: int, request: Request,
                       session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    li = _own_order_item(session, item_id, order_item_id, uid)
    if li is None:
        raise HTTPException(404, "Order not found")

    raw, coa, remove_coa = await _read_form(request)
    errors: dict[str, str] = {}
    header_values = _parse_order_header_fields(raw, session, uid, errors)
    line_values, line_errors = _parse_order_line_fields(raw)
    errors.update(line_errors)
    unit = _ordered_unit(raw["ordered_as"], PurchasingUnit.INDIVIDUAL, li.inventory_item.sold_in_vials, "ordered_as", errors)
    if not line_errors:
        # Saved as it was shown: keep the stored total, which an older line may not divide evenly.
        if (unit == li.unit_kind and line_values["quantity"] == li.units_ordered and line_values["cost_cents"] == li.unit_price_cents):
            line_values = {**line_values, "ordered_as": unit, "quantity": li.quantity, "cost_cents": li.cost_cents}
        else:
            line_values = _as_ordered(line_values, unit)

    new_arrival_date = li.order.arrival_date
    if li.order.arrival_date is not None:
        raw_arrival = str((await request.form()).get("arrival_date") or "").strip()
        new_arrival_date = _parse_arrival_date(
            header_values["order_date"] or li.order.order_date,
            header_values["shipped_date"], raw_arrival, errors)

    received_quantity = li.received_quantity
    if li.order.arrival_date is not None:
        raw_received = str((await request.form()).get("received_quantity") or "").strip()
        if raw_received:
            try:
                received_quantity = int(raw_received)
            except ValueError:
                errors["received_quantity"] = "Must be a whole number."
        if ("received_quantity" not in errors and received_quantity is not None
                and line_values["quantity"] is not None
                and not 0 <= received_quantity <= line_values["quantity"] * 2):
            errors["received_quantity"] = f"Must be between 0 and {line_values['quantity'] * 2} (double the {line_values['quantity']} ordered)."
        elif (received_quantity is not None and line_values["quantity"] is not None
                and received_quantity > line_values["quantity"] and not li.received_note):
            errors["received_quantity"] = "Over the ordered quantity needs a note: check the order in again to add one."

    new_medium = _parse_line_medium(li, str((await request.form()).get("line_medium") or "").strip(), "line_medium", errors)

    new_coa = None
    if not errors and coa:
        try:
            new_coa = await uploads.save_coa(coa)
        except uploads.UploadError as e:
            errors["coa"] = str(e)

    if errors:
        item = li.inventory_item
        return templates.TemplateResponse(
            request, "inventory/detail.html",
            {"item": item, "is_owner": True, "order_errors": errors, "order_form": raw,
            "editing_order": li,
            "arrived": _arrived_quantity(item),
            "sorted_order_items": sorted(item.order_items, key=lambda li: (li.order.order_date, li.id), reverse=True),
            **_detail_context(session, item, uid)},
            status_code=422)

    for key, value in header_values.items():
        setattr(li.order, key, value)
    for key, value in line_values.items():
        setattr(li, key, value)
    li.order.arrival_date = new_arrival_date
    li.received_quantity = received_quantity
    supply_stock.sync(li)
    if new_coa or remove_coa:
        uploads.delete_coa(li.coa_filename)
        li.coa_filename = new_coa
    if new_medium is not None:
        li.inventory_item = _item_for_line_medium(session, li, new_medium)
        supply_stock.sync(li)
    session.commit()
    return RedirectResponse(f"/inventory/{li.inventory_item_id}", status_code=303)


@router.get("/inventory/{item_id}/orders/{order_item_id}/coa")
def get_order_coa(item_id: int, order_item_id: int, session: Session = Depends(get_session),
                  uid: int = Depends(current_user_id)):
    item = _visible_item(session, item_id, uid)
    li = session.get(OrderItem, order_item_id) if item else None
    if item is None or li is None or li.inventory_item_id != item.id or not li.coa_filename:
        raise HTTPException(404, "No COA on file")
    path = uploads.coa_path(li.coa_filename)
    if not path.exists():
        raise HTTPException(404, "COA file is missing from disk")
    return FileResponse(path, media_type=uploads.media_type(li.coa_filename),
                        headers=file_headers(uploads.media_type(li.coa_filename)),
                        content_disposition_type="inline")


def _own_active_vial(session: Session, vial_id: int, uid: int) -> ActiveVial | None:
    vial = session.get(ActiveVial, vial_id)
    return vial if vial is not None and vial.owner_id == uid else None


@router.post("/active-vials/calibrate")
async def calibrate_active_vials(request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    form = await request.form()
    errors = calibrate.apply(session, uid, form)
    if errors:
        return _render_list(request, session, calibrate_errors=errors, calibrate_ids=form.getlist("vial_ids"), status_code=422)
    return RedirectResponse(_safe_next(form.get("next")), status_code=303)


@router.post("/active-vials/calibrate/skip")
async def skip_calibration(request: Request, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    form = await request.form()
    calibrate.skip(session, uid)
    return RedirectResponse(_safe_next(form.get("next")), status_code=303)


def _safe_next(raw) -> str:
    """Where to go after the prompt: the dashboard or the inventory page, nothing else."""
    return "/dashboard" if str(raw or "") == "/dashboard" else "/inventory#active-vials"


@router.post("/active-vials/{vial_id}/discard")
def discard_active_vial(vial_id: int, next: str = Form(""), session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    vial = _own_active_vial(session, vial_id, uid)
    if vial is None:
        raise HTTPException(404)
    vial.discarded_at = now_utc()
    session.commit()
    if _safe_next(next) == "/dashboard":                # disposed from the dashboard's alert: back to the dashboard
        return RedirectResponse("/dashboard", status_code=303)
    return RedirectResponse(f"/inventory?just_discarded={vial.inventory_item_id}#active-vials", status_code=303)


@router.post("/active-vials/{vial_id}/convert-to-pen")
def convert_vial_to_pen(vial_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    vial = _own_active_vial(session, vial_id, uid)
    if vial is None or vial.inventory_item.category == Category.BAC_WATER:
        raise HTTPException(404)
    plan = plan_pen_conversion(session, uid)
    if plan.errors:                       # every pen item must be in stock, or nothing is used and the vial stays as it is
        from urllib.parse import quote
        return RedirectResponse(f"/inventory?pen_error={quote('. '.join(plan.errors))}#active-vials", status_code=303)
    apply_plan(session, uid, plan, bac_days=session.get(User, uid).bac_bottle_days or BAC_BOTTLE_DAYS)
    vial.dispensing_method = DispensingMethod.PEN
    session.commit()
    return RedirectResponse("/inventory#active-vials", status_code=303)


@router.post("/active-vials/{vial_id}/snooze-prompt")
def snooze_active_vial_prompt(vial_id: int, session: Session = Depends(get_session),
                              uid: int = Depends(current_user_id)):
    vial = _own_active_vial(session, vial_id, uid)
    if vial is None:
        raise HTTPException(404)
    vial.last_discard_prompt_at = now_utc()
    session.commit()
    return {"ok": True}


# ---------------------------------------------------------------- JSON API
# Read-only JSON for the signed-in person's own items (the session gate protects it; there is no token access).

def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _to_json(item: InventoryItem) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "category": item.category.value,
        "available_count": item.available_count,
        "count": item.count,
        "vial_size_mg": item.vial_size_mg,
        "vial_size_unit": item.vial_size_unit.value,
        "medium": item.medium.value if item.medium else None,
        "volume_ml": item.volume_ml,
        "units_per_package": item.units_per_package,
        "storage": item.storage.value if item.storage else None,
        "cost": item.cost,
        "vendor": item.vendor,
        "notes": item.notes,
        "orders": [{
            "id": li.id, "quantity": li.quantity, "received_quantity": li.received_quantity,
            "received_note": li.received_note,
            "order_date": _iso(li.order.order_date), "shipped_date": _iso(li.order.shipped_date),
            "arrival_date": _iso(li.order.arrival_date), "tracking_site": li.order.tracking_site,
            "tracking_number": li.order.tracking_number, "vendor": li.order.vendor,
            "lot_number": li.lot_number, "cost": li.cost, "tax": li.order.tax,
            "shipping": li.order.shipping, "expiration_date": _iso(li.expiration_date),
            "has_coa": bool(li.coa_filename), "coa_vial_size_mg": li.coa_vial_size_mg,
            "coa_purity_pct": li.coa_purity_pct,
        } for li in sorted(item.order_items, key=lambda li: li.order.order_date, reverse=True)],
        "sales": [{
            "id": s.id, "quantity": s.quantity, "sale_date": _iso(s.sale_date), "price": s.price,
        } for s in item.sales],
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


@router.get("/api/inventory")
def api_list_inventory(session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    items = _own_items(session, uid)
    return [_to_json(i) for i in items]


@router.get("/api/inventory/{item_id}")
def api_get_inventory(item_id: int, session: Session = Depends(get_session), uid: int = Depends(current_user_id)):
    item = _own_item(session, item_id, uid)
    if item is None:
        raise HTTPException(404, "Inventory item not found")
    return _to_json(item)
