import base64
import json
import time

import pytest
from fastapi import HTTPException

from backend.services import security_service as security


def test_password_hash_roundtrip():
    hashed = security.hash_password("s3cret!")
    assert hashed.startswith("scrypt$")
    assert security.verify_password("s3cret!", hashed)
    assert not security.verify_password("wrong", hashed)
    assert not security.verify_password("s3cret!", "garbage")


def test_jwt_roundtrip():
    token = security.create_access_token("user-1", "manager")
    payload = security.decode_access_token(token)
    assert payload["sub"] == "user-1"
    assert payload["role"] == "manager"
    assert payload["exp"] > time.time()


def test_jwt_tampered_signature_rejected():
    token = security.create_access_token("user-1", "admin")
    header, payload, _ = token.split(".")
    tampered = f"{header}.{payload}.AAAA"
    assert security.decode_access_token(tampered) is None


def test_jwt_malformed_rejected():
    assert security.decode_access_token("not-a-jwt") is None
    assert security.decode_access_token("") is None


def test_jwt_expired_rejected():
    token = security.create_access_token("user-1", "admin")
    header, payload_b64, _ = token.split(".")
    payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=="))
    payload["exp"] = int(time.time()) - 10
    forged_payload = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    signed = security._sign(f"{header}.{forged_payload}")
    forged = f"{header}.{forged_payload}.{signed}"
    assert security.decode_access_token(forged) is None


def test_role_hierarchy_ordering():
    assert (
        security.role_rank("viewer")
        < security.role_rank("employee")
        < security.role_rank("manager")
        < security.role_rank("admin")
    )
    assert security.has_role({"role": "manager"}, "employee")
    assert not security.has_role({"role": "viewer"}, "employee")


def test_require_rank_enforces_minimum():
    checker = security.require_rank("manager")
    assert checker(user={"role": "manager"})["role"] == "manager"
    assert checker(user={"role": "admin"})["role"] == "admin"
    with pytest.raises(HTTPException) as exc:
        checker(user={"role": "employee"})
    assert exc.value.status_code == 403


def test_require_roles_exact_match():
    checker = security.require_roles("admin", "manager")
    assert checker(user={"role": "manager"})
    with pytest.raises(HTTPException):
        checker(user={"role": "employee"})
