# Login: `auth.py` y el login de la web

La app web es solo para el equipo: se entra con Google a través de Supabase Auth, y solo
las cuentas de la lista `ALLOWED_EMAILS` pueden usarla.

## Cómo funciona

```
Navegador ──"Ingresar con Google"──► Supabase Auth ──► Google ──► /auth/callback (sesión en cookies)
    │
    ├─ cada página: proxy.ts renueva la sesión; sin sesión o fuera de la lista → /login
    └─ cada pedido a /api/*: manda "Authorization: Bearer <token>"
                              └─ auth.py verifica la firma del token y el email → 401 / 403
```

La lista se controla **en los dos lados**: la web (`proxy.ts`) no muestra la app a cuentas de
afuera, y la API (`auth.py`) rechaza sus pedidos aunque alguien llame a la API directamente.
Sin lista, no entra nadie.

| Respuesta de la API | Cuándo |
|---|---|
| 401 | no hay token, el token es inválido o venció |
| 403 | el email no está en `ALLOWED_EMAILS` (o la lista está vacía) |

`/api/health` y `/api/options` no piden login. `/api/me` devuelve el usuario de la sesión.

## Qué cambia con el login

- Cada corrida guarda quién la ejecutó (`user_id`, `user_email`).
- El historial (`GET /api/runs`) es del equipo; `?mine=true` muestra solo las propias.
- `DELETE /api/runs/{id}` borra una corrida y su traza; solo la puede borrar quien la ejecutó.
- La barra lateral muestra el email de la sesión y el botón para salir.

## Variables de entorno

| Variable | Dónde | Para qué |
|---|---|---|
| `NEXT_PUBLIC_SUPABASE_URL` | web y API | proyecto de Supabase (la carga la integración de Vercel). En la API también sirve `SUPABASE_URL` |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` o `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | web | clave pública de Supabase (la carga la integración) |
| `ALLOWED_EMAILS` | web y API | emails del equipo separados por coma. **No va en el repositorio**: se carga en Vercel y en el `.env` local |
| `SUPABASE_JWT_SECRET` | API | solo si el proyecto firma los tokens con secreto compartido (proyectos viejos); los nuevos usan claves asimétricas y la API las lee sola |

**El login se activa solo cuando hay datos de Supabase en el entorno.** En local, sin esas
variables, la web y la API funcionan sin login, como antes; los tests también.

## Configuración (una vez)

1. **Google Cloud Console** → APIs y servicios → Credenciales → *Crear ID de cliente de OAuth*
   (tipo *Aplicación web*). En *URI de redireccionamiento autorizados*, agregar
   `https://<proyecto>.supabase.co/auth/v1/callback`.
2. **Supabase** → Authentication → Sign In / Providers → **Google**: activarlo y pegar el ID
   y el secreto de cliente.
3. **Supabase** → Authentication → URL Configuration:
   - *Site URL*: el dominio de producción en Vercel.
   - *Redirect URLs*: `https://<dominio-de-produccion>/**`, las previews
     (`https://*-<equipo>.vercel.app/**`) y `http://localhost:3000/**`.
4. **Vercel** → Settings → Environment Variables: `ALLOWED_EMAILS` (Production y Preview).
5. Redesplegar para que la web tome las variables.

## Por dentro

- `auth.py` acepta solo los algoritmos con los que firma Supabase: ES256 / RS256 (claves
  públicas del proyecto, leídas de `/auth/v1/.well-known/jwks.json`) o HS256 si hay
  `SUPABASE_JWT_SECRET`. Exige `aud = authenticated` (usuario con sesión), `exp` y `sub`.
- En la API, los endpoints reciben el usuario con `user: CurrentUser`; es `None` cuando el
  login no está activo.
- En la web: `lib/supabase/` (clientes), `lib/auth.ts` (lista de emails, solo en el
  servidor), `proxy.ts` (antes "middleware" en Next.js), `app/login/`,
  `app/auth/callback/route.ts` y `components/user-menu.tsx`.

## Tests

`tests/test_auth.py`: tokens válidos, de afuera de la lista, vencidos, sin sesión, firmados
con otra clave, sin firma, con claves asimétricas; lista vacía; y en la API, login exigido,
autor de cada corrida, historial compartido con filtro `mine` y borrado solo por el autor.
