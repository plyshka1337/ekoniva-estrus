"""Персональные учётные записи локального HTTPS-стенда."""

import argparse
import getpass
import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

ROLES = ("technician", "zootechnician", "manager", "admin")
USERNAME = re.compile(r"[a-zA-Z0-9._-]{1,64}\Z")


@dataclass(frozen=True)
class Account:
    role: str
    salt: bytes
    digest: bytes


def password_digest(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2)


def read_accounts(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Файл учётных записей должен содержать объект JSON")
    accounts = {}
    for username, data in raw.items():
        if not USERNAME.fullmatch(username) or not isinstance(data, dict):
            raise ValueError("Неверный формат учётной записи")
        try:
            role = data["role"]
            salt = bytes.fromhex(data["salt"])
            digest = bytes.fromhex(data["digest"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Неверный формат роли или хеша") from error
        if role not in ROLES or len(salt) != 16 or len(digest) != 32:
            raise ValueError("Неверная роль или длина хеша")
        accounts[username] = Account(role, salt, digest)
    return accounts


def save_accounts(path, accounts):
    rows = {name: dict(role=user.role, salt=user.salt.hex(), digest=user.digest.hex()) for name, user in accounts.items()}
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        pending = Path(file.name)
        try:
            json.dump(rows, file, indent=2, sort_keys=True)
            file.write("\n")
            file.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    upsert = actions.add_parser("set", help="Создать учётную запись или обновить пароль и роль")
    upsert.add_argument("username")
    upsert.add_argument("role", choices=ROLES)
    remove = actions.add_parser("remove", help="Отозвать учётную запись")
    remove.add_argument("username")
    args = parser.parse_args()
    if not USERNAME.fullmatch(args.username):
        parser.error("Логин должен содержать до 64 латинских букв, цифр или знаков . _ -")

    try:
        account = None
        if args.action == "set":
            password = getpass.getpass("Пароль: ")
            if not password or len(password) > 256 or not password.isascii():
                raise ValueError("Введите непустой ASCII-пароль длиной до 256 символов")
            if password != getpass.getpass("Повторите пароль: "):
                raise ValueError("Пароли различаются")
            salt = secrets.token_bytes(16)
            account = Account(args.role, salt, password_digest(password, salt))
        lock = args.file.with_name(f".{args.file.name}.lock")
        lock.mkdir()
        try:
            accounts = read_accounts(args.file) if args.file.exists() else {}
            if account is not None:
                accounts[args.username] = account
            elif accounts.pop(args.username, None) is None:
                raise ValueError("Учётная запись не найдена")
            save_accounts(args.file, accounts)
        finally:
            lock.rmdir()
    except (OSError, ValueError) as error:
        parser.exit(1, f"Учётные записи не обновлены. {error}\n")


if __name__ == "__main__":
    main()
