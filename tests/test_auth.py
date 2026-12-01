"""Login: verificación de tokens de Supabase, lista de emails y permisos en la API."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from fastapi.testclient import TestClient

from foco_social import auth
from foco_social.api import app
from foco_social.config import Settings
from foco_social.db.migrate import upgrade

SECRET = "secreto-de-prueba-con-al-menos-32-bytes!!"
TEAM = "ana@ejemplo.com, beto@ejemplo.com"
KEYWORDS = ["debate", "encuesta", "fraude", "voto", "inflacion"]


def token(email="ana@ejemplo.com", sub="11111111-1111-1111-1111-111111111111", **overrides):
    claims = {
        "sub": sub,
        "email": email,
        "aud": "authenticated",
        "exp": int(time.time()) + 3600,
        **overrides,
    }
    return jwt.encode(claims, SECRET, algorithm="HS256")


def settings(**kwargs):
    return Settings(
        _env_file=None, **{"supabase_jwt_secret": SECRET, "allowed_emails": TEAM, **kwargs}
    )


# --- verify_token -----------------------------------------------------------------


def test_valid_token_from_the_team():
    user = auth.verify_token(token("Ana@Ejemplo.com"), settings())
    assert user.email == "ana@ejemplo.com" and user.id.startswith("1111")


@pytest.mark.parametrize(
    ("bad_token", "status"),
    [
        (token(email="intruso@ejemplo.com"), 403),
        (token(exp=int(time.time()) - 10), 401),  # vencido
        (token(aud="anon"), 401),  # token de la clave anónima, sin sesión
        (
            jwt.encode({"sub": "x", "aud": "authenticated"}, "otro-secreto-de-32-bytes-minimo!!!"),
            401,
        ),
        ("no-es-un-jwt", 401),
    ],
)
def test_rejected_tokens(bad_token, status):
    with pytest.raises(HTTPException) as e:
        auth.verify_token(bad_token, settings())
    assert e.value.status_code == status


def test_unsigned_tokens_are_rejected():
    unsigned = jwt.encode(
        {"sub": "x", "email": "ana@ejemplo.com", "aud": "authenticated", "exp": 9e9},
        key=None,
        algorithm="none",
    )
    with pytest.raises(HTTPException) as e:
        auth.verify_token(unsigned, settings())
    assert e.value.status_code == 401


def test_without_allowed_emails_nobody_gets_in():
    with pytest.raises(HTTPException) as e:
        auth.verify_token(token(), settings(allowed_emails=""))
    assert e.value.status_code == 403


def test_asymmetric_tokens_are_checked_against_the_project_keys(monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    signed = jwt.encode(
        {"sub": "u-1", "email": "beto@ejemplo.com", "aud": "authenticated",
         "exp": int(time.time()) + 60},
        private_key,
        algorithm="ES256",
        headers={"kid": "clave-1"},
    )  # fmt: skip

    class FakeJwks:
        def get_signing_key_from_jwt(self, _token):
            return type("Key", (), {"key": private_key.public_key()})()

    monkeypatch.setattr(auth, "_jwks_client", lambda url: FakeJwks())
    s = Settings(_env_file=None, supabase_url="https://abc.supabase.co", allowed_emails=TEAM)
    assert auth.verify_token(signed, s).email == "beto@ejemplo.com"

    # Firmado con otra clave: rechazado
    other = jwt.encode(
        {"sub": "u-1", "email": "beto@ejemplo.com", "aud": "authenticated",
         "exp": int(time.time()) + 60},
        ec.generate_private_key(ec.SECP256R1()),
        algorithm="ES256",
    )  # fmt: skip
    with pytest.raises(HTTPException) as e:
        auth.verify_token(other, s)
    assert e.value.status_code == 401


def test_auth_is_off_without_supabase_settings():
    assert not Settings(_env_file=None).auth_enabled
    assert settings().auth_enabled


# --- API --------------------------------------------------------------------------


@pytest.fixture
def client(sample_csv, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    url = f"sqlite:///{(tmp_path / 'foco.db').as_posix()}"
    upgrade(url)
    for name, value in {
        "DATA_PATH": str(sample_csv),
        "LLM_PROVIDER": "none",
        "DATABASE_URL": url,
        "SUPABASE_JWT_SECRET": SECRET,
        "ALLOWED_EMAILS": TEAM,
    }.items():
        monkeypatch.setenv(name, value)
    return TestClient(app)


def bearer(email, sub):
    return {"Authorization": f"Bearer {token(email, sub)}"}


ANA = bearer("ana@ejemplo.com", "11111111-1111-1111-1111-111111111111")
BETO = bearer("beto@ejemplo.com", "22222222-2222-2222-2222-222222222222")


def test_api_requires_login_except_health_and_options(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/options").json()["auth_required"] is True
    assert client.get("/api/runs").status_code == 401
    assert client.post("/api/runs", json={"theme": "elecciones"}).status_code == 401
    assert client.get("/api/me", headers=ANA).json()["email"] == "ana@ejemplo.com"
    intruso = bearer("intruso@ejemplo.com", "33333333-3333-3333-3333-333333333333")
    assert client.get("/api/runs", headers=intruso).status_code == 403


def test_runs_record_their_author_and_only_the_author_deletes(client):
    body = {"theme": "elecciones", "keywords": KEYWORDS, "n_topics": 3, "use_llm": False}
    assert client.post("/api/runs", json={**body, "run_id": "run-de-ana"}, headers=ANA).is_success
    assert client.post("/api/runs", json={**body, "run_id": "run-de-beto"}, headers=BETO).is_success

    # El historial es del equipo; "mine" filtra las propias
    all_runs = client.get("/api/runs", headers=ANA).json()
    assert {r["user_email"] for r in all_runs["runs"]} == {"ana@ejemplo.com", "beto@ejemplo.com"}
    mine = client.get("/api/runs?mine=true", headers=ANA).json()
    assert [r["id"] for r in mine["runs"]] == ["run-de-ana"]

    assert client.delete("/api/runs/run-de-ana", headers=BETO).status_code == 403
    assert client.delete("/api/runs/run-de-ana", headers=ANA).status_code == 204
    assert client.get("/api/runs/run-de-ana", headers=ANA).status_code == 404
    assert client.delete("/api/runs/no-existe", headers=ANA).status_code == 404
