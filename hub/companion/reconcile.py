"""List ambiguous charges or record a confirmed local accounting adjustment."""

from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .__main__ import DEFAULT_DATA
from .ledger import Ledger


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    controls = parser.add_subparsers(dest="action", required=True)
    controls.add_parser(
        "list", help="Display unresolved reservation IDs, provider, job, time and held amount."
    )
    record = controls.add_parser(
        "record", help="Settle a local reservation after checking provider billing."
    )
    record.add_argument("reservation", type=int)
    record.add_argument(
        "--charge-usd", required=True, help="Confirmed amount from provider records, including zero."
    )
    record.add_argument("--basis", required=True, choices=("provider_activity", "provider_invoice"))
    args = parser.parse_args()
    if not args.data.is_file():
        parser.error("The local companion ledger does not exist.")
    ledger = Ledger(args.data)
    if args.action == "list":
        print(json.dumps(ledger.uncertain_reservations(), indent=2))
        return
    try:
        ledger.reconcile(args.reservation, Decimal(args.charge_usd), args.basis)
    except InvalidOperation:
        parser.error("Enter a valid decimal dollar amount.")
    except ValueError as error:
        parser.error(str(error))
    print("Recorded the confirmed local charge. The original job result and usage remain on record.")


if __name__ == "__main__":
    main()
