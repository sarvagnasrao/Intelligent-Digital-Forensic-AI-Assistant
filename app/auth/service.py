"""Authentication service with JWT tokens and password hashing."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import User, UserRole
from app.cases.models import Case
from app.config import get_config


# PBKDF2-HMAC-SHA256 is available on supported Python builds without a
# dependency. Legacy salted-SHA256 hashes remain readable and are upgraded on
# the next successful login.
_PBKDF2_ITERATIONS = 600_000

# Sign-in throttling. IDFA is a single-machine desktop application with no
# network login endpoint, so the policy is process-local: five consecutive
# failures for one username lock that name for 15 minutes. A successful sign-in
# clears the counter. This rate-limits online guessing; it does not replace OS
# account security or protect against someone with physical access who can kill
# the process (the state is deliberately in-memory, never persisted to a case).
MAX_FAILED_LOGINS = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60


@dataclass
class _LoginThrottle:
    failures: int = 0
    locked_until: float = 0.0
    last_attempt: float = 0.0


_login_throttles: dict[str, _LoginThrottle] = {}
_login_throttle_lock = threading.Lock()
# Indirection so isolated tests can advance time without sleeping.
_monotonic = time.monotonic


def _throttle_key(username: str) -> str:
    """Case-insensitive key; usernames themselves are never rewritten."""
    return username.strip().casefold()


def _prune_throttles(now: float) -> None:
    """Bound memory when an attacker tries many nonexistent usernames."""
    if len(_login_throttles) < 128:
        return
    for key, state in list(_login_throttles.items()):
        if state.locked_until <= now and now - state.last_attempt > LOGIN_LOCKOUT_SECONDS:
            _login_throttles.pop(key, None)


def is_login_locked(username: str) -> bool:
    """True while this username is inside its lockout window."""
    with _login_throttle_lock:
        state = _login_throttles.get(_throttle_key(username))
        return state is not None and state.locked_until > _monotonic()


def login_lockout_remaining(username: str) -> int:
    """Seconds left on a lockout, rounded up; zero when not locked."""
    with _login_throttle_lock:
        state = _login_throttles.get(_throttle_key(username))
        if state is None:
            return 0
        remaining = state.locked_until - _monotonic()
        return max(1, int(remaining + 0.999)) if remaining > 0 else 0


def clear_login_lockouts(username: str | None = None) -> None:
    """Clear throttling for one username or all of them.

    This is recovery/bookkeeping only: it never authenticates anyone and never
    changes a password. Lockouts also expire on their own.
    """
    with _login_throttle_lock:
        if username is None:
            _login_throttles.clear()
        else:
            _login_throttles.pop(_throttle_key(username), None)


def _record_login_failure(username: str, now: float) -> None:
    with _login_throttle_lock:
        state = _login_throttles.setdefault(_throttle_key(username), _LoginThrottle())
        state.last_attempt = now
        if state.locked_until > now:
            return
        # A previous lock has expired: the next failure starts a new window.
        if state.locked_until:
            state.failures = 0
            state.locked_until = 0.0
        state.failures += 1
        if state.failures >= MAX_FAILED_LOGINS:
            state.locked_until = now + LOGIN_LOCKOUT_SECONDS
        _prune_throttles(now)


def _record_login_success(username: str) -> None:
    with _login_throttle_lock:
        _login_throttles.pop(_throttle_key(username), None)


def hash_password(password: str) -> str:
    """Hash a password with a unique salt and a computationally expensive KDF."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


# A real PBKDF2 verification is also performed for unknown or inactive names,
# otherwise sign-in timing alone would reveal which usernames exist.
_DUMMY_PASSWORD_HASH = hash_password("idfa-no-such-account")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a PBKDF2 or legacy SHA-256 digest in constant time."""
    try:
        if hashed_password.startswith("pbkdf2_sha256$"):
            algorithm, iterations_text, salt_hex, digest_hex = hashed_password.split("$", 3)
            iterations = int(iterations_text)
            # Malformed or attacker-controlled stored hashes must not cause a
            # huge CPU allocation or be accepted with a trivial work factor.
            if algorithm != "pbkdf2_sha256" or not 100_000 <= iterations <= 1_500_000:
                return False
            salt = bytes.fromhex(salt_hex)
            stored = bytes.fromhex(digest_hex)
            if len(salt) < 16 or len(stored) != hashlib.sha256().digest_size:
                return False
            actual = hashlib.pbkdf2_hmac(
                "sha256", plain_password.encode("utf-8"), salt, iterations,
            )
            return hmac.compare_digest(actual, stored)
        if hashed_password.startswith("sha256$"):
            _, salt, digest_hex = hashed_password.split("$", 2)
            actual = hashlib.sha256((salt + plain_password).encode("utf-8")).hexdigest()
            return hmac.compare_digest(actual, digest_hex)
        return False
    except (ValueError, TypeError, OverflowError):
        return False


class AuthService:
    """Authentication and authorization service."""

    def __init__(self, session: Session):
        self.session = session
        self.config = get_config()

    # --- Password hashing ---
    def hash_password(self, password: str) -> str:
        return hash_password(password)

    def verify_password(self, plain_password: str, hashed_password: str) -> bool:
        return verify_password(plain_password, hashed_password)

    # --- Token management ---
    def create_access_token(self, data: dict, expires_delta: timedelta | None = None) -> str:
        to_encode = data.copy()
        expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=self.config.auth.access_token_expire_minutes))
        to_encode.update({"exp": expire, "type": "access"})
        return jwt.encode(to_encode, self.config.auth.secret_key, algorithm=self.config.auth.algorithm)

    def create_refresh_token(self, data: dict) -> str:
        to_encode = data.copy()
        expire = datetime.now(timezone.utc) + timedelta(days=self.config.auth.refresh_token_expire_days)
        to_encode.update({"exp": expire, "type": "refresh"})
        return jwt.encode(to_encode, self.config.auth.secret_key, algorithm=self.config.auth.algorithm)

    def decode_token(self, token: str) -> dict | None:
        try:
            payload = jwt.decode(token, self.config.auth.secret_key, algorithms=[self.config.auth.algorithm])
            return payload
        except JWTError:
            return None

    def verify_access_token(self, token: str) -> dict | None:
        payload = self.decode_token(token)
        if payload and payload.get("type") == "access":
            return payload
        return None

    def verify_refresh_token(self, token: str) -> dict | None:
        payload = self.decode_token(token)
        if payload and payload.get("type") == "refresh":
            return payload
        return None

    # --- User management ---
    def create_user(
        self,
        username: str,
        email: str,
        password: str,
        full_name: str,
        role: UserRole = UserRole.INVESTIGATOR,
        *,
        actor: User | None = None,
    ) -> User:
        """Create an account; only a persisted active administrator may do so.

        The only actorless exception is first-run provisioning: when the user
        table is empty an initial ADMIN may be created so application startup
        can establish the first account. That exception never applies to any
        other role or to a database that already has users.
        """
        if actor is None:
            user_count = int(self.session.execute(select(func.count(User.id))).scalar_one())
            if user_count != 0 or role != UserRole.ADMIN:
                raise PermissionError("An active administrator is required to create users")
        else:
            self.require_admin_actor(actor)
        user = User(
            username=username,
            email=email,
            password_hash=self.hash_password(password),
            full_name=full_name,
            role=role,
        )
        self.session.add(user)
        self.session.flush()
        return user

    def get_user_by_id(self, user_id: int) -> User | None:
        return self.session.get(User, user_id)

    def get_user_by_username(self, username: str) -> User | None:
        return self.session.execute(select(User).where(User.username == username)).scalar_one_or_none()

    def get_user_by_email(self, email: str) -> User | None:
        return self.session.execute(select(User).where(User.email == email)).scalar_one_or_none()

    def authenticate_user(self, username: str, password: str) -> User | None:
        """Verify credentials and apply the local lockout policy.

        A locked account returns ``None`` even with the correct password, and
        failed attempts on unknown usernames are throttled too, so the response
        never reveals whether a username exists.
        """
        if is_login_locked(username):
            verify_password(password, _DUMMY_PASSWORD_HASH)
            return None
        user = self.get_user_by_username(username)
        if not user or not user.is_active:
            verify_password(password, _DUMMY_PASSWORD_HASH)
            _record_login_failure(username, _monotonic())
            return None
        if not self.verify_password(password, user.password_hash):
            _record_login_failure(username, _monotonic())
            return None
        _record_login_success(username)
        # Existing installations keep their accounts: a successful login is
        # the safest opportunity to migrate their legacy salted SHA-256 hash.
        if user.password_hash.startswith("sha256$"):
            user.password_hash = self.hash_password(password)
            self.session.flush()
        return user

    def is_account_locked(self, username: str) -> bool:
        """Service-level view of the process-local sign-in throttle."""
        return is_login_locked(username)

    def lockout_remaining_seconds(self, username: str) -> int:
        """Seconds until this username can sign in again (zero if unlocked)."""
        return login_lockout_remaining(username)

    def clear_lockout(self, username: str | None = None) -> None:
        """Clear sign-in throttling for one username or for all of them."""
        clear_login_lockouts(username)

    def update_last_login(self, user_id: int) -> None:
        user = self.get_user_by_id(user_id)
        if user:
            user.last_login_at = datetime.now(timezone.utc)
            self.session.flush()

    def change_password(self, user_id: int, old_password: str, new_password: str) -> bool:
        """Self-service password change; requires the current password.

        Returns False (without changing anything) for an unknown user or a
        wrong current password. This does not bypass sign-in throttling.
        """
        user = self.get_user_by_id(user_id)
        if not user or not self.verify_password(old_password, user.password_hash):
            return False
        user.password_hash = self.hash_password(new_password)
        self.session.flush()
        return True

    def list_users(self, active_only: bool = True) -> list[User]:
        stmt = select(User)
        if active_only:
            stmt = stmt.where(User.is_active == True)
        return list(self.session.execute(stmt.order_by(User.username)).scalars().all())

    def update_user(
        self,
        user_id: int,
        *,
        actor: User | None = None,
        full_name: str | None = None,
        email: str | None = None,
        role: UserRole | None = None,
        is_active: bool | None = None,
    ) -> User | None:
        """Update a user's editable fields, enforcing admin/last-admin rules.

        Usernames are immutable: audit records and login history refer to them,
        and renaming one silently would break that trail. An administrator
        cannot demote or deactivate themselves, and the last active
        administrator cannot be demoted or deactivated by anyone.
        """
        admin = self.require_admin_actor(actor)
        user = self.get_user_by_id(user_id)
        if user is None:
            return None
        if admin.id == user_id:
            if role is not None and role != UserRole.ADMIN:
                raise PermissionError("You cannot remove your own administrator role")
            if is_active is False:
                raise PermissionError("You cannot deactivate your own account")
        if user.is_active and user.role == UserRole.ADMIN:
            demoting = role is not None and role != UserRole.ADMIN
            deactivating = is_active is False
            if (demoting or deactivating) and self._count_active_admins(
                exclude_user_id=user.id
            ) == 0:
                raise PermissionError("At least one active administrator is required")
        if full_name is not None:
            user.full_name = full_name
        if email is not None:
            user.email = email
        if role is not None:
            user.role = role
        if is_active is not None:
            user.is_active = is_active
        self.session.flush()
        return user

    def admin_reset_password(
        self, user_id: int, new_password: str, *, actor: User | None = None
    ) -> bool:
        """Set a new password without knowing the old one (administrator action)."""
        self.require_admin_actor(actor)
        user = self.get_user_by_id(user_id)
        if user is None:
            return False
        user.password_hash = self.hash_password(new_password)
        self.session.flush()
        return True

    def _count_active_admins(self, exclude_user_id: int | None = None) -> int:
        """Internal count primitive used by the authoritative service guards."""
        stmt = select(func.count(User.id)).where(
            User.is_active.is_(True), User.role == UserRole.ADMIN
        )
        if exclude_user_id is not None:
            stmt = stmt.where(User.id != exclude_user_id)
        return int(self.session.execute(stmt).scalar_one())

    def count_active_admins(
        self, exclude_user_id: int | None = None, *, actor: User | None = None
    ) -> int:
        """Count active administrators, optionally ignoring one account.

        An actor, when supplied, must be a persisted active administrator. The
        count itself is a read-only helper; the last-admin rule is enforced by
        ``update_user`` against the database, never by a GUI pre-check alone.
        """
        if actor is not None:
            self.require_admin_actor(actor)
        return self._count_active_admins(exclude_user_id)

    # --- Authorization ---
    def require_active_actor(self, actor: User | None) -> User:
        """Return the persisted actor or fail closed.

        A detached, expired or fabricated object (for example a UI model with a
        forged ``role``) never authorizes anything: only the database row does.
        """
        actor_id = getattr(actor, "id", None)
        stored = self.session.get(User, actor_id) if actor_id is not None else None
        if stored is None or not stored.is_active:
            raise PermissionError("An authenticated, active user is required")
        return stored

    def require_admin_actor(self, actor: User | None) -> User:
        """Return a persisted active administrator or fail closed."""
        stored = self.require_active_actor(actor)
        if stored.role != UserRole.ADMIN:
            raise PermissionError("An active administrator is required")
        return stored

    def require_case_access(
        self, actor: User | None, case_id: int, *, write: bool = False
    ) -> User:
        """Require a persisted active actor with access to this case."""
        stored = self.require_active_actor(actor)
        if write:
            allowed = self.user_can_write_case(stored, case_id)
            message = "An active user with write access to the case is required"
        else:
            allowed = self.user_can_access_case(stored, case_id)
            message = "An active user with access to the case is required"
        if not allowed:
            raise PermissionError(message)
        return stored

    def user_can_access_case(self, user: User, case_id: int) -> bool:
        """Return active-case visibility; archived cases are held separately."""
        if user is None or not user.is_active:
            return False
        case = self.session.get(Case, case_id)
        if case is None or case.archived_at is not None:
            return False
        if user.role == UserRole.ADMIN:
            return True
        return case.assignee_id == user.id or case.created_by_id == user.id

    def user_can_modify_case(self, user: User, case_id: int) -> bool:
        """Check if user can modify a case (admin, creator, or assignee)."""
        return self.user_can_access_case(user, case_id)

    def user_can_write_case(self, user: User | None, case_id: int) -> bool:
        """Check if user can perform write operations on a case.
        
        READ_ONLY users can never write, regardless of case assignment.
        ADMIN and INVESTIGATOR users can write if they have case access.
        None user returns False.
        """
        if user is None or not user.is_active:
            return False
        if user.role == UserRole.READ_ONLY:
            return False
        return self.user_can_access_case(user, case_id)

    def user_is_admin(self, user: User) -> bool:
        return user.role == UserRole.ADMIN

    def get_user_cases(self, user: User) -> list[Case]:
        """Return non-archived cases for an active user's navigation.

        Role and active status are read from the persisted row, not from a
        possibly stale or forged caller object.
        """
        user_id = getattr(user, "id", None)
        stored = self.session.get(User, user_id) if user_id is not None else None
        if stored is None or not stored.is_active:
            return []
        stmt = select(Case).where(Case.archived_at.is_(None))
        if stored.role != UserRole.ADMIN:
            stmt = stmt.where(
                (Case.assignee_id == stored.id) | (Case.created_by_id == stored.id)
            )
        return list(self.session.execute(stmt.order_by(Case.updated_at.desc())).scalars().all())

    # --- Token pair generation ---
    def create_token_pair(self, user: User) -> tuple[str, str]:
        data = {"sub": str(user.id), "username": user.username, "role": user.role.value}
        access_token = self.create_access_token(data)
        refresh_token = self.create_refresh_token(data)
        return access_token, refresh_token