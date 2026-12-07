from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.schemas.auth import LoginRequest, Token
from app.models.user import User
from app.schemas.user import UserCreate, UserResponse
from app.services.auth_service import authenticate_user, register_user, revoke_tokens
from app.utils.dependencies import get_current_user
from app.utils.login_limiter import client_address, login_limiter
from app.utils.rate_limit import check_limiter
from app.utils.security import create_access_token

router = APIRouter(prefix="/auth", tags=["Authentication"])


def issue_token(user: User) -> Token:
    """A signed access token for `user` (carrying its token_version) with the profile."""
    access_token = create_access_token(subject=user.id, role=user.role, token_version=user.token_version or 0)
    return Token(access_token=access_token, token_type="bearer", user=UserResponse.model_validate(user))


@router.post(
    "/register",
    response_model=Token,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
def register(user_in: UserCreate, request: Request, db: Session = Depends(get_db)):
    """Creates a new user, hashes password, and returns a JWT access token with profile.

    One client address may create REGISTER_RATE_LIMIT_PER_HOUR accounts per hour (429 after that).
    """
    if settings.REGISTER_RATE_LIMIT_PER_HOUR > 0:
        wait = check_limiter.hit(
            f"register:{client_address(request)}", [(settings.REGISTER_RATE_LIMIT_PER_HOUR, 3600.0)]
        )
        if wait is not None:
            minutes = max(1, -(-wait // 60))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many new accounts from this network. Please try again in {minutes} minute{'s' if minutes != 1 else ''}.",
                headers={"Retry-After": str(wait)},
            )
    user = register_user(db, user_in)
    return issue_token(user)


@router.post(
    "/login",
    response_model=Token,
    summary="Authenticate user and issue JWT token",
)
def login(credentials: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """Verifies user credentials and issues a signed JWT access token.

    Repeated failures from the same client are refused with 429 for a while
    (see app/utils/login_limiter.py).
    """
    client = client_address(request)
    account_key = f"account:{client}:{str(credentials.email).strip().lower()}"
    client_key = f"client:{client}"
    window = settings.LOGIN_LOCKOUT_MINUTES * 60

    wait = login_limiter.retry_after(
        {
            account_key: settings.LOGIN_MAX_FAILURES_PER_ACCOUNT,
            client_key: settings.LOGIN_MAX_FAILURES_PER_CLIENT,
        },
        window,
    )
    if wait is not None:
        minutes = max(1, -(-wait // 60))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed sign-in attempts. Please try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(wait)},
        )

    user = authenticate_user(db, credentials.email, credentials.password)
    if not user:
        login_limiter.record_failure([account_key, client_key])
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password entered.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    login_limiter.reset(account_key)
    return issue_token(user)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Sign out: end every session of this account",
)
def logout(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Revokes the caller's token and every other token of the account (all devices).

    Access tokens are stateless JWTs, so one token cannot be revoked on its own without a
    denylist; instead the account's token_version is raised, which ends all of its sessions.
    """
    revoke_tokens(db, current_user)
