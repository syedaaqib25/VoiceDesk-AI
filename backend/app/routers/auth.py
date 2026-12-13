"""Cookie-based access for console operators."""

from fastapi import APIRouter, HTTPException, Request, Response

from app.models import LoginRequest, UserProfile
from app.services.auth import COOKIE, authenticate, revoke, session_user

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response) -> UserProfile:
    state = request.app.state
    email = payload.email.strip().lower()
    ip = request.client.host if request.client else "unknown"
    if not state.login_limiter.reserve(ip, email):
        raise HTTPException(
            429, "Too many sign-in attempts. Try again in a minute.", headers={"Retry-After": "60"}
        )
    ttl = state.settings.auth_session_ttl_hours * 3600
    result = authenticate(state.database, email, payload.password.get_secret_value(), ttl)
    if not result:
        raise HTTPException(401, "Invalid email or password.")
    user, token = result
    if previous := request.cookies.get(COOKIE):
        revoke(state.database, previous)
    response.set_cookie(
        COOKIE,
        token,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=state.settings.is_production(),
    )
    response.headers["Cache-Control"] = "no-store"
    return user


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    if token := request.cookies.get(COOKIE):
        revoke(request.app.state.database, token)
    response.delete_cookie(
        COOKIE, httponly=True, secure=request.app.state.settings.is_production(), samesite="lax"
    )


@router.get("/me")
def me(request: Request, response: Response) -> UserProfile:
    user = session_user(request.app.state.database, request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Sign in to continue.")
    response.headers["Cache-Control"] = "no-store"
    return user
