from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.user import User
from app.routers.auth import issue_token
from app.schemas.auth import Token
from app.schemas.user import PasswordChange, UserResponse, UserUpdate
from app.services.auth_service import change_password, update_profile
from app.utils.dependencies import get_current_user
from app.utils.login_limiter import login_limiter

router = APIRouter(prefix="/users", tags=["Users"])


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get current authenticated user profile",
)
def get_me(current_user: User = Depends(get_current_user)):
    """Returns the profile of the currently logged-in user."""
    return UserResponse.model_validate(current_user)


@router.patch(
    "/me",
    response_model=UserResponse,
    summary="Change the signed-in user's display name",
)
def update_me(
    update: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Updates the profile. The email is the sign-in name and cannot be changed here."""
    return UserResponse.model_validate(update_profile(db, current_user, update.name))


@router.post(
    "/me/password",
    response_model=Token,
    summary="Change the signed-in user's password",
)
def update_password(
    change: PasswordChange,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Checks the current password, sets the new one and ends every other session.

    Returns a fresh token so the device that made the change stays signed in. Wrong current
    passwords count like failed sign-ins (LOGIN_MAX_FAILURES_PER_ACCOUNT, then 429).
    """
    key = f"password:{current_user.id}"
    window = settings.LOGIN_LOCKOUT_MINUTES * 60
    wait = login_limiter.retry_after({key: settings.LOGIN_MAX_FAILURES_PER_ACCOUNT}, window)
    if wait is not None:
        minutes = max(1, -(-wait // 60))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many wrong passwords. Please try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(wait)},
        )
    if not change_password(db, current_user, change.current_password, change.new_password):
        login_limiter.record_failure([key])
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The current password is incorrect.")
    login_limiter.reset(key)
    return issue_token(current_user)
