"""resolution dismissals: candidate pairs marked "not a match" (docs/STEP6-SPEC.md §1)

Guarded like 0003: skipped when the table already exists. The SQLite FTS5 search
index is not part of the Alembic schema: it is created (and rebuilt when stale) at
startup by ``ogi.store.search_store.ensure_search_index``; PostgreSQL uses ILIKE.

Revision ID: 0005_resolution
Revises: 0004_agent_pipeline
Create Date: 2026-11-28 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '0005_resolution'
down_revision: Union[str, Sequence[str], None] = '0004_agent_pipeline'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_tables() -> set[str]:
    if context.is_offline_mode():  # `--sql` rendering: no live DB to inspect
        return set()
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    """Upgrade schema."""
    if 'resolution_dismissals' in _existing_tables():
        return
    op.create_table('resolution_dismissals',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('pair_key', sqlmodel.sql.sqltypes.AutoString(length=80), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'pair_key', name='uq_resolution_dismissals_pair')
    )
    with op.batch_alter_table('resolution_dismissals', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_resolution_dismissals_project_id'), ['project_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('resolution_dismissals', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_resolution_dismissals_project_id'))

    op.drop_table('resolution_dismissals')
