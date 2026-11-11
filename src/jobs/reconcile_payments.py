"""
@module: reconcile payments

Command line job: once a day, compare the paid registrations of the last 60 days with what
Mercado Pago says (see PaymentReconciliationService). It reads, and refunds two things: a second
approved payment of a seat the webhook did not refund (a duplicate), with the reason
`duplicate_payment`, and a seat given back whose refund never happened (cancelled, payment
applied, no refund mark, signed up for since REFUND_ON_THE_SPOT_SINCE), with the reason
`registration_cancelled`; both with the refund key of the webhook and a notice to the player. It
changes nothing else.

    python src/jobs/reconcile_payments.py

It looks for (a) an approved payment on a cancelled registration that was not refunded,
(b) a refund that failed, and (c) a registration holding a seat in a paid tournament with no
approved payment, or whose payment was refunded, charged back or cancelled. Each of the three
has its own window and limit, and (c) only looks at registrations made since the checkout went
live (CHECKOUT_LIVE_SINCE). The duplicates are searched, up to 300 registrations a run and the
newest first, in the registrations that applied a payment, with the window of (c); a refund the
gateway refuses is a finding (`duplicate_refund_failed`), as is a seat given back whose refund
the gateway refuses (`given_back_refund_failed`). Each finding is one
ERROR line (registration, tournament, payment and type, no token and no personal data). It exits
1 when there is any finding, or when a limit left registrations unchecked (the run covered only
part of what it should), which makes the run of the scheduler fail and warn the owner, and 0 when
everything matches, writing a summary.
"""

import argparse
import logging
import os
import sys
from typing import Optional

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# pylint: disable=wrong-import-position
from application.services.payment_reconciliation_service import PaymentReconciliationService
from utils.sql_db_utils import DbUtils

logger = logging.getLogger("jobs.reconcile_payments")


def main(argv: Optional[list[str]] = None) -> int:
    """Run one reconciliation on one connection, closed at the end.

    Args:
        argv (Optional[list[str]]): the arguments, none are accepted
    Returns:
        int: the exit code, 0 when everything matches, 1 on a finding or a failure
    """
    parser = argparse.ArgumentParser(description="Reconcile the payments with Mercado Pago.")
    parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s", force=True
    )

    try:
        with DbUtils.shared():
            run = PaymentReconciliationService().reconcile()
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.error("The reconciliation failed: %s", exc)

        return 1

    if run.truncated:
        logger.error(
            "Reconciliation: cobertura parcial, %s inscrições não conferidas.", run.unchecked
        )

    if run.findings:
        logger.error(
            "Reconciliation: %s registration(s) checked, %s finding(s).",
            run.checked,
            len(run.findings),
        )

    if run.findings or run.truncated:
        return 1

    logger.info(
        "Reconciliation: %s registration(s) checked, nothing found (%s refund(s) made).",
        run.checked,
        run.refunded,
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
