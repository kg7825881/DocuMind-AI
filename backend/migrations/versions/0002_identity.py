"""People, memberships, login sessions, one-time links and the audit log."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Like app_current_tenant(): NULL unless set for this transaction, so policies match nothing.
    op.execute("""
        CREATE FUNCTION app_current_user() RETURNS uuid
        LANGUAGE sql STABLE PARALLEL SAFE
        AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$
    """)
    op.execute("""
        CREATE FUNCTION app_login_email() RETURNS citext
        LANGUAGE sql STABLE PARALLEL SAFE
        AS $$ SELECT NULLIF(current_setting('app.login_email', true), '')::citext $$
    """)

    op.execute("""
        CREATE TABLE users (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            email citext NOT NULL UNIQUE CHECK (length(email) BETWEEN 3 AND 254),
            display_name text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 100),
            password_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # An admin can reset a member's password. If one person could belong to two
    # organizations, that would let one organization take over access to the other,
    # so UNIQUE (user_id) must stay until resets are redesigned.
    op.execute("""
        CREATE TABLE memberships (
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            user_id uuid NOT NULL REFERENCES users (id),
            role text NOT NULL CHECK (role IN ('admin', 'user')),
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, user_id),
            CONSTRAINT memberships_one_organization UNIQUE (user_id)
        )
    """)
    op.execute("""
        CREATE TABLE sessions (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            user_id uuid NOT NULL,
            user_agent text,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            UNIQUE (tenant_id, id),
            FOREIGN KEY (tenant_id, user_id) REFERENCES memberships (tenant_id, user_id)
        )
    """)
    op.execute("CREATE INDEX sessions_user ON sessions (user_id) WHERE revoked_at IS NULL")
    op.execute("""
        CREATE TABLE refresh_tokens (
            token_hash bytea PRIMARY KEY CHECK (length(token_hash) = 32),
            tenant_id uuid NOT NULL,
            session_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            used_at timestamptz,
            FOREIGN KEY (tenant_id, session_id)
                REFERENCES sessions (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX refresh_tokens_session ON refresh_tokens (session_id)")
    op.execute("""
        CREATE TABLE invites (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            purpose text NOT NULL CHECK (purpose IN ('join', 'reset')),
            email citext NOT NULL CHECK (length(email) BETWEEN 3 AND 254),
            role text CHECK (role IN ('admin', 'user')),
            user_id uuid,
            token_hash bytea NOT NULL UNIQUE CHECK (length(token_hash) = 32),
            created_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            FOREIGN KEY (tenant_id, user_id) REFERENCES memberships (tenant_id, user_id),
            FOREIGN KEY (tenant_id, created_by) REFERENCES memberships (tenant_id, user_id),
            CHECK ((purpose = 'join' AND role IS NOT NULL AND user_id IS NULL)
                OR (purpose = 'reset' AND role IS NULL AND user_id IS NOT NULL))
        )
    """)
    op.execute("CREATE INDEX invites_open ON invites (tenant_id, email) WHERE used_at IS NULL")
    # No foreign key on actor_id: the record must outlive the person's account.
    op.execute("""
        CREATE TABLE audit_events (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            actor_id uuid,
            action text NOT NULL,
            target_type text,
            target_id uuid,
            details jsonb NOT NULL DEFAULT '{}',
            ip inet,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX audit_events_tenant ON audit_events (tenant_id, id DESC)")

    for table in ("memberships", "sessions", "refresh_tokens", "invites", "audit_events"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (tenant_id = app_current_tenant())
            WITH CHECK (tenant_id = app_current_tenant())
        """)
    # Login must find a verified user's organization before one can be set. Read only,
    # so nobody can change their own role this way.
    op.execute("""
        CREATE POLICY own_membership ON memberships FOR SELECT
        USING (user_id = app_current_user())
    """)

    # A person is visible to fellow members, to themselves, and to a login attempt
    # that names their email. Only they can create or change their own row.
    op.execute("ALTER TABLE users ENABLE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY visible_users ON users FOR SELECT
        USING (
            id = app_current_user()
            OR email = app_login_email()
            OR EXISTS (SELECT 1 FROM memberships m
                       WHERE m.user_id = users.id AND m.tenant_id = app_current_tenant())
        )
    """)
    op.execute("CREATE POLICY create_self ON users FOR INSERT WITH CHECK (id = app_current_user())")
    op.execute("CREATE POLICY update_self ON users FOR UPDATE USING (id = app_current_user())")

    # The worker needs none of this, so it gets no access.
    op.execute("GRANT SELECT, INSERT ON users, memberships, sessions TO documind_api")
    op.execute("GRANT SELECT, INSERT ON refresh_tokens, invites, audit_events TO documind_api")
    op.execute("GRANT UPDATE (password_hash, display_name) ON users TO documind_api")
    op.execute("GRANT UPDATE (role, is_active) ON memberships TO documind_api")
    op.execute("GRANT UPDATE (expires_at, revoked_at) ON sessions TO documind_api")
    op.execute("GRANT UPDATE (used_at) ON refresh_tokens TO documind_api")
    op.execute("GRANT UPDATE (expires_at, used_at) ON invites TO documind_api")


def downgrade() -> None:
    op.execute(
        "DROP TABLE audit_events, invites, refresh_tokens, sessions, memberships, users CASCADE"
    )
    op.execute("DROP FUNCTION app_login_email()")
    op.execute("DROP FUNCTION app_current_user()")
