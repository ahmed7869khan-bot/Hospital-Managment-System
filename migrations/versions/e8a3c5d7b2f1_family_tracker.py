"""family tracker: attendants of an admission and tracker events

Revision ID: e8a3c5d7b2f1
Revises: c4f1a9d2e7b3
Create Date: 2026-12-05 15:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'e8a3c5d7b2f1'
down_revision = 'c4f1a9d2e7b3'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('family_contacts',
                    sa.Column('id', sa.Integer(), nullable=False),
                    sa.Column('patient_id', sa.Integer(), nullable=False),
                    sa.Column('admission_id', sa.Integer(), nullable=False),
                    sa.Column('name', sa.String(length=120), nullable=False),
                    sa.Column('phone', sa.String(length=20), nullable=False),
                    sa.Column('relation', sa.String(length=40), nullable=True),
                    sa.Column('lang', sa.String(length=2), nullable=False),
                    sa.Column('consent_by', sa.String(length=20), nullable=False),
                    sa.Column('consent_name', sa.String(length=120), nullable=False),
                    sa.Column('token', sa.String(length=40), nullable=False),
                    sa.Column('active', sa.Boolean(), nullable=False),
                    sa.Column('added_by', sa.Integer(), nullable=True),
                    sa.Column('added_at', sa.DateTime(), nullable=True),
                    sa.Column('removed_at', sa.DateTime(), nullable=True),
                    sa.ForeignKeyConstraint(['added_by'], ['users.id'], ),
                    sa.ForeignKeyConstraint(['admission_id'], ['admissions.id'], ),
                    sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], ),
                    sa.PrimaryKeyConstraint('id'),
                    sa.UniqueConstraint('token'))
    with op.batch_alter_table('family_contacts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_family_contacts_patient_id'), ['patient_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_family_contacts_admission_id'), ['admission_id'], unique=False)
    op.create_table('tracker_events',
                    sa.Column('id', sa.Integer(), nullable=False),
                    sa.Column('admission_id', sa.Integer(), nullable=False),
                    sa.Column('surgery_id', sa.Integer(), nullable=True),
                    sa.Column('kind', sa.String(length=20), nullable=False),
                    sa.Column('location', sa.String(length=120), nullable=True),
                    sa.Column('at', sa.DateTime(), nullable=False),
                    sa.Column('created_by', sa.Integer(), nullable=True),
                    sa.Column('ref', sa.String(length=40), nullable=False),
                    sa.ForeignKeyConstraint(['admission_id'], ['admissions.id'], ),
                    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
                    sa.ForeignKeyConstraint(['surgery_id'], ['surgeries.id'], ),
                    sa.PrimaryKeyConstraint('id'),
                    sa.UniqueConstraint('admission_id', 'kind', 'surgery_id', 'ref', name='uq_tracker_event'))
    with op.batch_alter_table('tracker_events', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_tracker_events_admission_id'), ['admission_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_tracker_events_at'), ['at'], unique=False)


def downgrade():
    with op.batch_alter_table('tracker_events', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_tracker_events_at'))
        batch_op.drop_index(batch_op.f('ix_tracker_events_admission_id'))
    op.drop_table('tracker_events')
    with op.batch_alter_table('family_contacts', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_family_contacts_admission_id'))
        batch_op.drop_index(batch_op.f('ix_family_contacts_patient_id'))
    op.drop_table('family_contacts')
