"""Opt-in verification workspace data, separate from personal Studio runs."""
from alembic import op
from spaceforge_mvp.enterprise.schema import install
revision = "002"
down_revision = "001"

def upgrade():
    install(op.get_bind())

def downgrade():
    raise RuntimeError("Retain enterprise evidence. Roll back application code or restore a pre-upgrade snapshot.")
