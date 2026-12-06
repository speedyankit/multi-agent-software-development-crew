import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Local expense tracker")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add")
    add.add_argument("amount")
    add.add_argument("description")
    commands.add_parser("list")
    commands.add_parser("total")
    args = parser.parse_args()

    ledger = Path("expenses.json")
    expenses = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else []
    if args.command == "add":
        try:
            amount = Decimal(args.amount)
            if not amount.is_finite() or amount < 0:
                parser.error("amount must be finite and positive")
        except InvalidOperation:
            parser.error("amount must be a number")
        expenses.append({"amount": str(amount), "description": args.description})
        ledger.write_text(json.dumps(expenses), encoding="utf-8")
    elif args.command == "list":
        for entry in expenses:
            print(f'{Decimal(entry["amount"]):.2f} {entry["description"]}')
    else:
        total = sum((Decimal(entry["amount"]) for entry in expenses), Decimal("0"))
        print(f"{total:.2f}")


if __name__ == "__main__":
    main()
