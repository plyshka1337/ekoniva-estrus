import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from .accounts import ROLES, password_digest, read_accounts

load_dotenv()

security = HTTPBasic()

USERS = {role: f"API_{role.upper()}_PASSWORD" for role in ROLES}

CONFIRM_ROLES = {
    "technician",
    "zootechnician",
    "admin",
}


def get_current_user(
    credentials: HTTPBasicCredentials = Depends(security),
):
    named_path = os.getenv("API_USERS_FILE")
    if named_path:
        return authenticate_account(Path(named_path), credentials)

    variable = USERS.get(credentials.username)
    expected = os.getenv(variable) if variable else None

    if not expected or not secrets.compare_digest(
        credentials.password.encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise invalid_credentials()

    return {
        "username": credentials.username,
        "role": credentials.username,
    }


def invalid_credentials():
    return HTTPException(
        status_code=401,
        detail="Invalid username or password",
        headers={"WWW-Authenticate": "Basic"},
    )


def authenticate_account(path, credentials):
    try:
        account = read_accounts(path).get(credentials.username)
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=503, detail="Accounts unavailable") from error

    if len(credentials.password) > 256:
        raise invalid_credentials()
    digest = password_digest(credentials.password, account.salt if account else bytes(16))
    expected = account.digest if account else bytes(32)
    if not secrets.compare_digest(digest, expected) or account is None:
        raise invalid_credentials()
    return {"username": credentials.username, "role": account.role}
