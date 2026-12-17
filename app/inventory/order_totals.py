"""What an order cost, from the person's own lines: items, shipping and tax."""

from app.models import Order, OrderItem


def order_totals(order: Order, lines: list[OrderItem]) -> dict:
    """`lines` are the caller's own lines. When the order also holds someone else's, only the caller's share of the
    shipping and tax counts. A line with no cost is reported as `missing`, so a partial sum is never shown as the full price.
    Amounts are in cents; shipping and tax are None when they were not entered."""
    shared = len(order.items) > len(lines)

    def fee(whole: int | None, share: str) -> int | None:
        if whole is None or not shared:
            return whole
        return sum(getattr(li, share) for li in lines)

    shipping = fee(order.shipping_cents, "allocated_shipping_cents")
    tax = fee(order.tax_cents, "allocated_tax_cents")
    items = sum(li.cost_cents or 0 for li in lines)
    missing = sum(li.cost_cents is None for li in lines)
    return {"items": items, "shipping": shipping, "tax": tax, "total": items + (shipping or 0) + (tax or 0),
            "missing": missing, "shared": shared, "entered": missing < len(lines) or shipping is not None or tax is not None}
