"""doctor OPD schedules, leave days and the online slot a patient picked

Revision ID: c4f1a9d2e7b3
Revises: b3e8f2a61d47
Create Date: 2026-12-05 10:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'c4f1a9d2e7b3'
down_revision = 'b3e8f2a61d47'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('doctor_schedules',
                    sa.Column('id', sa.Integer(), nullable=False),
                    sa.Column('doctor_id', sa.Integer(), nullable=False),
                    sa.Column('weekday', sa.Integer(), nullable=False),
                    sa.Column('start', sa.String(length=5), nullable=False),
                    sa.Column('end', sa.String(length=5), nullable=False),
                    sa.Column('slot_minutes', sa.Integer(), nullable=False),
                    sa.ForeignKeyConstraint(['doctor_id'], ['users.id'], ),
                    sa.PrimaryKeyConstraint('id'))
    with op.batch_alter_table('doctor_schedules', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_doctor_schedules_doctor_id'), ['doctor_id'], unique=False)
    op.create_table('doctor_leaves',
                    sa.Column('id', sa.Integer(), nullable=False),
                    sa.Column('doctor_id', sa.Integer(), nullable=False),
                    sa.Column('from_date', sa.Date(), nullable=False),
                    sa.Column('to_date', sa.Date(), nullable=False),
                    sa.Column('reason', sa.String(length=120), nullable=True),
                    sa.Column('created_by', sa.Integer(), nullable=True),
                    sa.Column('created_at', sa.DateTime(), nullable=True),
                    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
                    sa.ForeignKeyConstraint(['doctor_id'], ['users.id'], ),
                    sa.PrimaryKeyConstraint('id'))
    with op.batch_alter_table('doctor_leaves', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_doctor_leaves_doctor_id'), ['doctor_id'], unique=False)
    with op.batch_alter_table('appointment_requests', schema=None) as batch_op:
        batch_op.add_column(sa.Column('preferred_time', sa.String(length=5), nullable=True))


def downgrade():
    with op.batch_alter_table('appointment_requests', schema=None) as batch_op:
        batch_op.drop_column('preferred_time')
    with op.batch_alter_table('doctor_leaves', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_doctor_leaves_doctor_id'))
    op.drop_table('doctor_leaves')
    with op.batch_alter_table('doctor_schedules', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_doctor_schedules_doctor_id'))
    op.drop_table('doctor_schedules')
