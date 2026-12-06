FREE_SHIPPING_THRESHOLD = 5000
STANDARD_FEE = 499


def shipping_fee(subtotal_cents):
    if subtotal_cents > FREE_SHIPPING_THRESHOLD:
        return 0
    return STANDARD_FEE
