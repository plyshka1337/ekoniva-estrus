import os
import secrets

from dotenv import load_dotenv
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials

load_dotenv()

security = HTTPBasic()

USERS = {
    "technician": "API_TECHNICIAN_PASSWORD",
    "zootechnician": "API_ZOOTECHNICIAN_PASSWORD",
    "manager": "API_MANAGER_PASSWORD",
    "admin": "API_ADMIN_PASSWORD",
}

CONFIRM_ROLES = {
    "technician",
    "zootechnician",
    "admin",
}


def get_current_user(
    credentials: HTTPBasicCredentials = Depends(security),
):
    variable = USERS.get(credentials.username)
    expected = os.getenv(variable) if variable else None

    if not expected or not secrets.compare_digest(
        credentials.password.encode("utf-8"),
        expected.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Basic"},
        )

    return {
        "username": credentials.username,
        "role": credentials.username,
    }