"""agent pipeline: run phase, ordered plan and discoveries (docs/STEP5-SPEC.md)

Adds three columns to ``agent_runs`` with server defaults so existing rows stay
valid. Guarded like 0002: columns that already exist are skipped. The new
``plan`` step type needs no DDL (step types are a non-native VARCHAR enum).

Revision ID: 0004_agent_pipeline
Revises: 0003_clusters
Create Date: 2026-11-27 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004_agent_pipeline'
down_revision: Union[str, Sequence[str], None] = '0003_clusters'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_columns(table: str) -> set[str]:
    if context.is_offline_mode():  # `--sql` rendering: no live DB to inspect
        return set()
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Upgrade schema."""
    columns = _existing_columns('agent_runs')
    with op.batch_alter_table('agent_runs', schema=None) as batch_op:
        if 'phase' not in columns:
            batch_op.add_column(sa.Column(
                'phase',
                sa.Enum('plan', 'execute', 'synthesis', 'done', name='agentrunphase', native_enum=False, length=16),
                server_default='plan',
                nullable=False,
            ))
        if 'plan' not in columns:
            batch_op.add_column(sa.Column('plan', sa.JSON(), server_default='[]', nullable=False))
        if 'discoveries' not in columns:
            batch_op.add_column(sa.Column('discoveries', sa.JSON(), server_default='[]', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('agent_runs', schema=None) as batch_op:
        batch_op.drop_column('discoveries')
        batch_op.drop_column('plan')
        batch_op.drop_column('phase')
