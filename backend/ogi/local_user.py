"""The single implicit local user.

OGI is a single-user local application without login. Tables that still carry
``user_id``/``owner_id`` columns (agent settings, API keys, transform settings,
audit logs, projects) are all written with this constant id. ``init_db``
ensures the matching ``profiles`` row exists so foreign keys hold on PostgreSQL.
"""
from __future__ import annotations

from uuid import UUID

LOCAL_USER_ID = UUID("00000000-0000-0000-0000-000000000000")
LOCAL_USER_EMAIL = "local@localhost"
