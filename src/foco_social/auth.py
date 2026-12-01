"""Login con Supabase Auth: verificación del token y lista de emails permitidos.

La web inicia sesión con Google a través de Supabase y manda el token de acceso en cada
pedido (`Authorization: Bearer <token>`). Acá se verifica la firma y que el email esté en
ALLOWED_EMAILS.

El login se activa solo cuando hay datos de Supabase en el entorno (SUPABASE_URL o
SUPABASE_JWT_SECRET), como en Vercel. En local y en los tests, sin esas variables, la API
no pide login.
"""

from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import Header, HTTPException

from foco_social.config import Settings, get_settings

# Algoritmos con los que firma Supabase: claves asimétricas (proyectos nuevos) o el
# secreto compartido (proyectos anteriores). Nunca se acepta "none" ni otro algoritmo.
ASYMMETRIC_ALGORITHMS = ["ES256", "RS256"]
AUDIENCE = "authenticated"  # el rol de un usuario con sesión iniciada


@dataclass(frozen=True)
class User:
    id: str
    email: str


def verify_token(token: str, settings: Settings) -> User:
    """Devuelve el usuario del token o lanza HTTPException 401 / 403."""
    try:
        algorithm = jwt.get_unverified_header(token).get("alg")
        if algorithm == "HS256" and settings.supabase_jwt_secret:
            key, algorithms = settings.supabase_jwt_secret, ["HS256"]
        elif algorithm in ASYMMETRIC_ALGORITHMS and settings.supabase_url:
            key = _jwks_client(settings.supabase_url).get_signing_key_from_jwt(token).key
            algorithms = ASYMMETRIC_ALGORITHMS
        else:
            raise jwt.InvalidAlgorithmError(f"Algoritmo no admitido: {algorithm}")
        claims = jwt.decode(
            token,
            key,
            algorithms=algorithms,
            audience=AUDIENCE,
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(401, "La sesión venció: volvé a iniciar sesión") from e
    except jwt.PyJWTError as e:
        raise HTTPException(401, "Token inválido: volvé a iniciar sesión") from e

    email = (claims.get("email") or "").strip().lower()
    allowed = settings.allowed_email_set
    if not allowed:
        # Sin lista no entra nadie: el proyecto es solo para el equipo
        raise HTTPException(403, "No hay emails habilitados (falta ALLOWED_EMAILS)")
    if email not in allowed:
        raise HTTPException(403, f"{email or 'Esta cuenta'} no está habilitada para Foco Social")
    return User(id=claims["sub"], email=email)


def current_user(authorization: str | None = Header(None)) -> User | None:
    """Dependencia de FastAPI: el usuario del pedido, o None si el login no está activo."""
    settings = get_settings()
    if not settings.auth_enabled:
        return None
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Iniciá sesión para usar Foco Social")
    return verify_token(token, settings)


@lru_cache(maxsize=2)
def _jwks_client(supabase_url: str) -> jwt.PyJWKClient:
    # Claves públicas del proyecto; PyJWKClient las guarda en memoria y las renueva
    return jwt.PyJWKClient(
        f"{supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json", lifespan=3600
    )
