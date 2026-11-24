from datetime import datetime, timezone
from uuid import UUID

from sqlmodel import SQLModel, Field, Column, DateTime

class UserProfile(SQLModel, table=True):
    __tablename__ = "profiles"
    
    id: UUID = Field(primary_key=True)
    email: str = ""
    display_name: str = ""
    avatar_url: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), sa_column=Column(DateTime(timezone=True)))
    last_active_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


