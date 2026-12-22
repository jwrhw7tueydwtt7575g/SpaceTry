"""Version 002. No changes to existing accounts or consumer resources."""

from sqlalchemy import (
    MetaData,
    Table,
    Column,
    String,
    BigInteger,
    JSON,
    Index,
    UniqueConstraint,
)
from ..product.db import now

metadata = MetaData()


def table(name, fields, unique=()):
    columns = [
        Column("id", String(128), primary_key=True),
        Column("created", BigInteger, nullable=False, default=now),
    ]
    for item in fields.split():
        field, _, kind = item.partition(":")
        columns.append(
            Column(
                field, {"": String, "i": BigInteger, "j": JSON}[kind], nullable=False
            )
        )
    t = Table(
        "ent_" + name,
        metadata,
        *columns,
        *(UniqueConstraint(*u.split()) for u in unique),
    )
    if "org" in t.c:
        Index(
            "ix_" + t.name + "_scope",
            t.c.org,
            *([t.c.project] if "project" in t.c else []),
            t.c.created,
        )
    return t


orgs = table("organizations", "name retention:i quota:i used:i head seq:i state")
members = table(
    "memberships",
    "org user_id email role status origin external",
    ["org user_id", "org email"],
)
Index("ix_ent_user", members.c.user_id, members.c.status)
projects = table("projects", "org name", ["org name"])
teams = table("teams", "org name people:j", ["org name"])
invites = table("invitations", "org email role expiry:i")
keys = table("keys", "org issuer scopes:j expiry:i label")
sso = table("connections", "org settings:j", ["org"])
challenges = table("challenges", "org expiry:i")
mfa = table("mfa", "cipher enabled:i last:i")
events = table(
    "audit", "org seq:i actor action resource ip request_id previous hash", ["org seq"]
)
records = table(
    "records",
    "org project kind code version:i content:j digest",
    ["org project kind code version"],
)
jobs = table(
    "campaigns",
    "org project actor config:j state progress:i due:i cancel:i result:j expires:i",
)
artifacts = table("artifacts", "org project job actor mime size:i sha256 expires:i")


def install(connection):
    metadata.create_all(connection)
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(
            """CREATE OR REPLACE FUNCTION ent_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF TG_TABLE_NAME='ent_records' AND TG_OP='DELETE' AND EXISTS(SELECT 1 FROM ent_organizations WHERE id=OLD.org AND state='closing') THEN RETURN OLD; END IF; RAISE EXCEPTION 'immutable enterprise history'; END $$"""
        )
        for t in ("ent_audit", "ent_records", "ent_artifacts"):
            connection.exec_driver_sql(
                f"CREATE TRIGGER {t}_immutable BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION ent_immutable()"
            )
    elif connection.dialect.name == "sqlite":
        for t in ("ent_audit", "ent_records", "ent_artifacts"):
            for verb in ("UPDATE", "DELETE"):
                guard = (
                    "WHEN NOT EXISTS(SELECT 1 FROM ent_organizations WHERE id=OLD.org AND state='closing')"
                    if t == "ent_records" and verb == "DELETE"
                    else ""
                )
                connection.exec_driver_sql(
                    f"CREATE TRIGGER IF NOT EXISTS {t}_{verb} BEFORE {verb} ON {t} {guard} BEGIN SELECT RAISE(ABORT,'immutable enterprise history'); END"
                )


sessions = table("sessions", "org user_id expiry:i purpose")
