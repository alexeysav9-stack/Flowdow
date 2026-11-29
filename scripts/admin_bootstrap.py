"""Bootstrap helper for checking and creating the initial Flowdow admin account."""

import argparse
import base64
import json
import os
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def _decode_payload(raw_b64: str) -> dict[str, str]:
    """Decodes a base64-encoded UTF-8 JSON payload, ignoring any stray BOM or whitespace."""
    cleaned = re.sub(r"[^A-Za-z0-9+/=]", "", raw_b64.lstrip("\ufeff"))
    if not cleaned:
        raise ValueError("Empty administrator payload.")
    raw_bytes = base64.b64decode(cleaned.encode("ascii"))
    data = json.loads(raw_bytes.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Payload must decode to a JSON object.")
    return {
        "username": str(data.get("username", "")).strip(),
        "email": str(data.get("email", "")).strip(),
        "password": str(data.get("password", "")),
    }


def check_admin_exists() -> int:
    """Prints YES if an active superuser or ADMIN role user exists, otherwise NO."""
    import django

    django.setup()
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    has_admin = (
        user_model.objects.filter(is_active=True, is_superuser=True).exists()
        or user_model.objects.filter(is_active=True, role="ADMIN").exists()
    )
    print("YES" if has_admin else "NO")
    return 0


def create_admin_from_payload(raw_b64: str) -> int:
    """Validates and creates an active ADMIN superuser from a base64 JSON payload."""
    import django

    django.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError

    payload = _decode_payload(raw_b64)
    username = payload["username"]
    email = payload["email"]
    password = payload["password"]

    if not username:
        print("VALIDATION_ERROR:Username cannot be empty.")
        return 2

    user_model = get_user_model()
    if user_model.objects.filter(username=username).exists():
        print("USERNAME_EXISTS")
        return 3

    candidate = user_model(username=username, email=email, role="ADMIN")
    try:
        validate_password(password, user=candidate)
    except ValidationError as exc:
        print("VALIDATION_ERROR:" + " ".join(exc.messages))
        return 2

    user_model.objects.create_superuser(
        username=username,
        email=email,
        password=password,
        role="ADMIN",
    )
    print("CREATED_OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Flowdow initial administrator bootstrapper")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="Check whether an admin exists")
    group.add_argument(
        "--create",
        action="store_true",
        help="Create admin from FLOWDOW_ADMIN_PAYLOAD_B64 env var or stdin",
    )
    args = parser.parse_args(argv)

    if args.check:
        return check_admin_exists()

    raw_b64 = os.environ.get("FLOWDOW_ADMIN_PAYLOAD_B64", "").strip()
    if not raw_b64:
        raw_b64 = sys.stdin.read()
    return create_admin_from_payload(raw_b64)


if __name__ == "__main__":
    raise SystemExit(main())
