from typing import Annotated

from fastapi import Depends, HTTPException, Path, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.services.auth_service import get_user_by_id
from app.utils.security import decode_access_token

# List endpoints report how many rows exist across all pages in this header.
TOTAL_COUNT_HEADER = "X-Total-Count"

# Largest value of a PostgreSQL `integer` column (every id here). Bigger ids and offsets are
# refused with 422 instead of overflowing the database driver (a 500).
MAX_DB_INT = 2_147_483_647
# Path ids (submission_id, dispute_id): 1 .. MAX_DB_INT, else 422.
DbId = Annotated[int, Path(ge=1, le=MAX_DB_INT)]

# Swagger shows an "Authorize" box where the access_token from /auth/login is pasted.
bearer_scheme = HTTPBearer(auto_error=False, description="Paste the access_token returned by /auth/login")


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Dependency that extracts, decodes, and validates JWT token to fetch the current user."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate authentication credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token is missing.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(credentials.credentials)
    if not payload:
        raise credentials_exception

    # Tokens are issued with the user ID as subject. The role is always read
    # from the database, so a demoted admin loses access immediately.
    subject = str(payload.get("sub") or "")
    if not subject.isdigit():
        raise credentials_exception

    user = get_user_by_id(db, int(subject))
    if user is None:
        raise credentials_exception
    # Signed out or password changed since this token was issued. Tokens from before token
    # versions existed carry no "ver" and count as version 0.
    if payload.get("ver", 0) != (user.token_version or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This session has ended. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


def get_current_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """Dependency enforcing administrator role authorization."""
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: administrator privileges required.",
        )
    return current_user
