"""home service requests (website)

Revision ID: a7d3e91c5b20
Revises: 52f40ca8bb76
Create Date: 2026-12-03 12:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'a7d3e91c5b20'
down_revision = '52f40ca8bb76'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'home_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('mobile', sa.String(length=20), nullable=False),
        sa.Column('address', sa.String(length=300), nullable=False),
        sa.Column('pincode', sa.String(length=10), nullable=True),
        sa.Column('preferred_date', sa.Date(), nullable=True),
        sa.Column('preferred_time', sa.String(length=20), nullable=True),
        sa.Column('details', sa.String(length=1000), nullable=True),
        sa.Column('uhid', sa.String(length=20), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('note', sa.String(length=255), nullable=True),
        sa.Column('ip', sa.String(length=45), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('handled_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['handled_by'], ['users.id'], name='fk_home_requests_handled_by_users'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('home_requests', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_home_requests_created_at'), ['created_at'], unique=False)


def downgrade():
    with op.batch_alter_table('home_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_home_requests_created_at'))
    op.drop_table('home_requests')
