"""Emergenze e script, da dentro il contenitore: `python -m app.users reset NOME` e `python -m app.users key NOME ETICHETTA`."""
import argparse
import getpass
import sys

from app.users import passwords, store


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.users")
    commands = parser.add_subparsers(dest="command", required=True)
    reset = commands.add_parser("reset", help="una password nuova; chiude tutte le sessioni")
    key = commands.add_parser("key", help="una chiave per uno script; il valore si vede solo ora")
    for command in (reset, key):
        command.add_argument("name")
    key.add_argument("label")
    args = parser.parse_args()

    store.init_db()
    user = store.by_name(args.name)
    if user is None:
        print(f"Nessun utente «{args.name}».", file=sys.stderr)
        return 1
    if args.command == "key":
        try:
            print(store.create_key(user.id, args.label)[1])
        except store.Exists:
            print(f"C'è già una chiave «{args.label}».", file=sys.stderr)
            return 1
        return 0
    password = getpass.getpass("Password nuova: ")
    if not passwords.MIN_CHARS <= len(password) <= passwords.MAX_CHARS or password != getpass.getpass("Ripeti: "):
        print(f"Le due password devono essere uguali, da {passwords.MIN_CHARS} a {passwords.MAX_CHARS} caratteri.", file=sys.stderr)
        return 1
    store.set_password(user.id, password)
    print("Password cambiata. Tutte le sessioni sono chiuse.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
