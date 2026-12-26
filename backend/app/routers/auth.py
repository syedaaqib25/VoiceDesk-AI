"""Cookie-based access for console operators."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.models import LoginRequest, PasswordChangeRequest, SignupRequest, UserProfile
from app.services.auth import (
    COOKIE,
    authenticate,
    change_password,
    require_access,
    revoke,
    session_user,
    signup,
)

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
    return _set_session(request, response, result, ttl)


@router.post("/signup", status_code=201)
def register(payload: SignupRequest, request: Request, response: Response) -> UserProfile:
    state = request.app.state
    ip = request.client.host if request.client else "unknown"
    if not state.signup_limiter.reserve(ip, payload.email):
        raise HTTPException(429, "Too many sign-up attempts.", headers={"Retry-After": "60"})
    ttl = state.settings.auth_session_ttl_hours * 3600
    result = signup(state.database, payload, ttl)
    return _set_session(request, response, result, ttl)


@router.post("/password", dependencies=[Depends(require_access)])
def password(payload: PasswordChangeRequest, request: Request, response: Response) -> UserProfile:
    state = request.app.state
    access = request.state.access
    if access.user_id is None or access.is_superadmin:
        raise HTTPException(403, "Only workspace user sessions can change passwords.")
    ip = request.client.host if request.client else "unknown"
    if not state.login_limiter.reserve(ip, f"password:{access.user_id}"):
        raise HTTPException(
            429, "Too many attempts. Try again in a minute.", headers={"Retry-After": "60"}
        )
    ttl = state.settings.auth_session_ttl_hours * 3600
    result = change_password(access, payload, ttl)
    return _set_session(request, response, result, ttl, rotated=True)


def _set_session(
    request: Request,
    response: Response,
    result: tuple[UserProfile, str],
    ttl: int,
    *,
    rotated: bool = False,
):
    state = request.app.state
    user, token = result
    if not rotated and (previous := request.cookies.get(COOKIE)):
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
