"""clusters: named, coloured groups of entities (docs/STEP4-SPEC.md §1)

Guarded like 0002: the table is skipped when it already exists (a SQLite file
may have received it from create_all before the migration ran).

Revision ID: 0003_clusters
Revises: 0002_agent_api
Create Date: 2026-11-26 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '0003_clusters'
down_revision: Union[str, Sequence[str], None] = '0002_agent_api'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_tables() -> set[str]:
    if context.is_offline_mode():  # `--sql` rendering: no live DB to inspect
        return set()
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    """Upgrade schema."""
    if 'clusters' in _existing_tables():
        return
    op.create_table('clusters',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('name', sqlmodel.sql.sqltypes.AutoString(length=120), nullable=False),
    sa.Column('color', sqlmodel.sql.sqltypes.AutoString(), server_default='#8E8E93', nullable=False),
    sa.Column('collapsed', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('entity_ids', sa.JSON(), server_default='[]', nullable=False),
    sa.Column('notes', sa.Text(), server_default='', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('clusters', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_clusters_project_id'), ['project_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('clusters', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_clusters_project_id'))

    op.drop_table('clusters')
