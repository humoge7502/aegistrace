"""v0.11.0 WebAuthn passkeys, WebAuthn challenges and SAML request state.

Revision ID: a1f2c3d4e5f6
Revises: c9f4a1d7b2e3
Create Date: 2027-01-01 23:45:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1f2c3d4e5f6"
down_revision: Union[str, None] = "c9f4a1d7b2e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_passkeys",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("credential_id", sa.String(length=512), nullable=False),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column("sign_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("transports", sa.JSON(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False, server_default="passkey"),
        sa.Column("aaguid", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("backed_up", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_passkeys_tenant_id", "user_passkeys", ["tenant_id"], unique=False)
    op.create_index("ix_user_passkeys_user_id", "user_passkeys", ["user_id"], unique=False)
    op.create_index("ix_user_passkeys_user", "user_passkeys", ["user_id"], unique=False)
    op.create_index("ix_user_passkeys_credential_id", "user_passkeys", ["credential_id"], unique=True)

    op.create_table(
        "webauthn_challenges",
        sa.Column("challenge", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("rp_id", sa.String(length=255), nullable=False),
        sa.Column("origin", sa.String(length=400), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("challenge"),
    )

    op.create_table(
        "saml_states",
        sa.Column("request_id", sa.String(length=120), nullable=False),
        sa.Column("relay_state", sa.String(length=400), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("request_id"),
    )

    op.create_table(
        "scim_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("external_id", sa.String(length=240), nullable=True),
        sa.Column("member_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scim_groups_tenant_id", "scim_groups", ["tenant_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_scim_groups_tenant_id", table_name="scim_groups")
    op.drop_table("scim_groups")
    op.drop_table("saml_states")
    op.drop_table("webauthn_challenges")
    op.drop_index("ix_user_passkeys_credential_id", table_name="user_passkeys")
    op.drop_index("ix_user_passkeys_user", table_name="user_passkeys")
    op.drop_index("ix_user_passkeys_user_id", table_name="user_passkeys")
    op.drop_index("ix_user_passkeys_tenant_id", table_name="user_passkeys")
    op.drop_table("user_passkeys")
