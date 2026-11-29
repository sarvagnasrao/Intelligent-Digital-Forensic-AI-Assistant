"""Case lifecycle service with persisted-actor authorization and audit events."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth.models import Case, User, UserRole
from app.auth.service import AuthService
from app.audit.service import AuditService


_ALLOWED_STATUS = frozenset({"open", "active", "on_hold", "closed"})
_ALLOWED_PRIORITY = frozenset({"low", "medium", "high", "critical"})


class CaseService:
    """Own case creation, visibility, updates, archiving and restoration."""

    def __init__(self, session: Session):
        self.session = session
        self.auth = AuthService(session)
        self.audit = AuditService(session)

    def list_cases(self, actor: User) -> list[Case]:
        """Return only non-archived cases visible to the persisted actor."""
        return self.auth.get_user_cases(actor)

    def get_case_stats(self, actor: User) -> dict[str, int]:
        """Calculate dashboard metrics only over cases the actor can access."""
        cases = self.list_cases(actor)
        statuses = [str(case.status or "").casefold() for case in cases]
        priorities = [str(case.priority or "").casefold() for case in cases]
        return {
            "total": len(cases),
            "active": sum(status in {"open", "active"} for status in statuses),
            "on_hold": sum(status == "on_hold" for status in statuses),
            "closed": sum(status == "closed" for status in statuses),
            "needs_attention": sum(
                status == "open" and priority in {"high", "critical"}
                for status, priority in zip(statuses, priorities)
            ),
        }

    def get_case_by_id(self, case_id: int, *, actor: User | None) -> Case | None:
        """Return a case only after checking access against the persisted actor."""
        self.auth.require_case_access(actor, case_id)
        return self.session.scalar(
            select(Case)
            .options(selectinload(Case.assignee), selectinload(Case.creator))
            .where(Case.id == case_id, Case.archived_at.is_(None))
        )

    def create_case(
        self,
        *,
        case_id: str,
        title: str,
        description: str | None = None,
        objective: str | None = None,
        priority: str = "medium",
        created_by: User,
        assignee_id: int | None = None,
        status: str = "open",
    ) -> Case:
        """Create a case; assignment to another user is administrator-only."""
        actor = self.auth.require_active_actor(created_by)
        if actor.role == UserRole.READ_ONLY:
            raise PermissionError("Read-only users cannot create cases")
        if not case_id or len(case_id.strip()) > 64:
            raise ValueError("Case ID must contain 1–64 characters")
        if not title or len(title.strip()) > 256:
            raise ValueError("Case title must contain 1–256 characters")
        status = str(status or "open").strip().casefold()
        priority = str(priority or "medium").strip().casefold()
        if status not in _ALLOWED_STATUS or priority not in _ALLOWED_PRIORITY:
            raise ValueError("Invalid case status or priority")
        if assignee_id is not None:
            if actor.role != UserRole.ADMIN:
                raise PermissionError("Only administrators may assign a case to another user")
            assignee = self.session.get(User, assignee_id)
            if assignee is None or not assignee.is_active or assignee.role not in {
                UserRole.ADMIN, UserRole.INVESTIGATOR
            }:
                raise ValueError("The selected assignee is unavailable")
        case = Case(
            case_id=case_id.strip(),
            title=title.strip(),
            description=description,
            objective=objective,
            status=status,
            priority=priority,
            created_by_id=actor.id,
            assignee_id=assignee_id,
        )
        self.session.add(case)
        self.session.flush()
        self.audit.log_case_create(actor, case.id, {
            "case_id": case.case_id,
            "title": case.title,
            "priority": case.priority,
            "assignee_id": case.assignee_id,
        })
        return case

    def update_case(
        self,
        case_id: int,
        *,
        title: str | None = None,
        description: str | None = None,
        objective: str | None = None,
        priority: str | None = None,
        status: str | None = None,
        assignee_id: int | None = None,
        actor: User | None,
    ) -> Case | None:
        """Update a case with writer authorization and administrator-only reassignment."""
        persisted_actor = self.auth.require_case_access(actor, case_id, write=True)
        case = self.session.get(Case, case_id)
        if case is None:
            return None
        changes: dict[str, object] = {}
        if title is not None:
            title = title.strip()
            if not title or len(title) > 256:
                raise ValueError("Case title must contain 1–256 characters")
            if title != case.title:
                changes["title"] = {"from": case.title, "to": title}
                case.title = title
        if description is not None and description != case.description:
            changes["description_changed"] = True
            case.description = description
        if objective is not None and objective != case.objective:
            changes["objective_changed"] = True
            case.objective = objective
        if priority is not None:
            priority = str(priority).strip().casefold()
            if priority not in _ALLOWED_PRIORITY:
                raise ValueError("Invalid case priority")
            if priority != case.priority:
                changes["priority"] = {"from": case.priority, "to": priority}
                case.priority = priority
        if status is not None:
            status = str(status).strip().casefold()
            if status not in _ALLOWED_STATUS:
                raise ValueError("Invalid case status")
            if status != case.status:
                changes["status"] = {"from": case.status, "to": status}
                case.status = status
                case.closed_at = datetime.now(UTC) if status == "closed" else None
        if assignee_id != case.assignee_id:
            if persisted_actor.role != UserRole.ADMIN:
                raise PermissionError("Only administrators may change case assignment")
            if assignee_id is not None:
                assignee = self.session.get(User, assignee_id)
                if assignee is None or not assignee.is_active or assignee.role not in {
                    UserRole.ADMIN, UserRole.INVESTIGATOR
                }:
                    raise ValueError("The selected assignee is unavailable")
            changes["assignee_id"] = {"from": case.assignee_id, "to": assignee_id}
            case.assignee_id = assignee_id
        if changes:
            case.updated_at = datetime.now(UTC)
            self.session.flush()
            self.audit.log_case_update(persisted_actor, case.id, changes)
        return case

    def archive_case(self, case_id: int, actor: User, reason: str | None = None) -> bool:
        """Archive a case reversibly; only a persisted administrator may do so."""
        persisted_actor = self.auth.require_admin_actor(actor)
        case = self.session.get(Case, case_id)
        if case is None or case.archived_at is not None:
            return False
        case.archived_at = datetime.now(UTC)
        case.archived_by_id = persisted_actor.id
        case.archive_reason = (reason or "").strip()[:512] or None
        self.session.flush()
        self.audit.log_event(
            event_type="case", action="archive", result="success",
            user=persisted_actor, case_id=case.id, target_type="case",
            target_id=case.id, details={"reason": case.archive_reason},
        )
        return True

    def list_archived_cases(self, actor: User) -> list[Case]:
        """List archived cases for administrators only."""
        self.auth.require_admin_actor(actor)
        return list(self.session.scalars(
            select(Case)
            .options(selectinload(Case.assignee), selectinload(Case.creator))
            .where(Case.archived_at.is_not(None))
            .order_by(Case.archived_at.desc())
        ).all())

    def restore_case(self, case_id: int, actor: User) -> bool:
        """Restore a previously archived case without changing its evidence records."""
        persisted_actor = self.auth.require_admin_actor(actor)
        case = self.session.get(Case, case_id)
        if case is None or case.archived_at is None:
            return False
        case.archived_at = None
        case.archived_by_id = None
        case.archive_reason = None
        case.updated_at = datetime.now(UTC)
        self.session.flush()
        self.audit.log_event(
            event_type="case", action="restore", result="success",
            user=persisted_actor, case_id=case.id, target_type="case",
            target_id=case.id,
        )
        return True
