"""
@module: service fee domain
"""

# What the platform charges the player on top of the entry fee, in percent.
# The store keeps the whole entry fee; this share is the platform's, and it is
# not refunded when a decklist refund gives the entry fee back.
SERVICE_FEE_PERCENT = 7


def service_fee(entry_fee: int) -> int:
    """Service fee owed on an entry fee, rounded half up to the cent.

    Integer arithmetic on purpose: `round` on a float rounds half to even, and
    R$ 1,50 would then cost 10 cents of fee instead of 11.

    Args:
        entry_fee (int): entry fee of the tournament, in cents, never negative
    Returns:
        int: service fee in cents, 0 for a free tournament
    """
    return (entry_fee * SERVICE_FEE_PERCENT + 50) // 100


def total_due(entry_fee: int) -> int:
    """What the player pays to take a seat: the entry fee plus the service fee.

    Args:
        entry_fee (int): entry fee of the tournament, in cents
    Returns:
        int: total in cents, the amount a payment gateway is to charge
    """
    return entry_fee + service_fee(entry_fee)
