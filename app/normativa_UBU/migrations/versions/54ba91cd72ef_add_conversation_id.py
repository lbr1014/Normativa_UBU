"""Group successive RAG questions in one conversation."""
from alembic import op
import sqlalchemy as sa

revision = "54ba91cd72ef"
down_revision = "d4c3b2a1f0e9"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("consultas", "rag_query_state"):
        op.add_column(table, sa.Column("conversation_id", sa.Integer(), nullable=True))
        op.create_index(f"ix_{table}_conversation_id", table, ["conversation_id"])


def downgrade():
    for table in ("rag_query_state", "consultas"):
        op.drop_index(f"ix_{table}_conversation_id", table_name=table)
        op.drop_column(table, "conversation_id")
