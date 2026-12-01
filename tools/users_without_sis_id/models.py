"""Domain model for the users-without-SIS-ID report: one flagged user, built from Canvas JSON and flattened to a report row."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class UserRecord:
    """One Canvas user flagged as missing an SIS ID."""

    id: int
    name: str
    sortable_name: str
    login_id: str
    email: str
    created_at: str
    last_login: str

    @classmethod
    def from_api(cls, data: dict) -> "UserRecord":
        """Build a record from one Canvas user object, turning missing or null fields into empty strings."""
        return cls(
            id=data["id"],
            name=data.get("name") or "",
            sortable_name=data.get("sortable_name") or "",
            login_id=data.get("login_id") or "",
            email=data.get("email") or "",
            created_at=data.get("created_at") or "",
            last_login=data.get("last_login") or "",
        )

    def to_row(self) -> dict:
        """Flatten the record into the plain dict stored in the job result and served by /rows."""
        return {
            "id": self.id,
            "name": self.name,
            "sortable_name": self.sortable_name,
            "login_id": self.login_id,
            "email": self.email,
            "created_at": self.created_at,
            "last_login": self.last_login,
        }
