"""Billing helpers."""


def calc_total(items):
    """Add up the prices of the items."""
    return sum(item["price"] for item in items)


def compute_tax(amount):
    return round(amount * 0.2, 2)


def invoice(items):
    # TODO: round money
    return calc_total(items) + compute_tax(calc_total(items))
