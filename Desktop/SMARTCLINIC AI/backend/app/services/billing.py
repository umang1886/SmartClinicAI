from collections.abc import Mapping, Sequence


def calculate_invoice_total(charges: Sequence[Mapping[str, object]]) -> int:
    return sum(int(charge["qty"]) * int(charge["unit_price_paise"]) for charge in charges)
