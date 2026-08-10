from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import (
    CheckConstraint,
    Connection,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    inspect,
)
from sqlalchemy.engine import Engine

from . import models as _models  # noqa: F401
from .database import Base

PUBLISHED_BASELINE_REVISION = "3fd3579beb7a"  # pragma: allowlist secret
CURRENT_SCHEMA_SHAPE_REVISION = "9b2f4d18c6a1"  # pragma: allowlist secret
ALEMBIC_VERSION_TABLE = "alembic_version"
SCHEMA_LOCK_ID = 7_345_730_331


class SchemaPreparationError(RuntimeError):
    """Raised when an unversioned schema cannot be identified without guessing."""


@dataclass(frozen=True)
class TableShape:
    columns: tuple[tuple[str, str, int | None, bool | None, bool, str | None], ...]
    primary_key: tuple[str, ...]
    foreign_keys: tuple[tuple[tuple[str, ...], str, tuple[str, ...]], ...]
    unique_constraints: tuple[tuple[str | None, tuple[str, ...]], ...]
    check_constraints: tuple[tuple[str, str], ...]
    indexes: tuple[tuple[str | None, tuple[str, ...], bool], ...]


SchemaShape = dict[str, TableShape]


def _alembic_config(connection: Connection) -> Config:
    api_root = Path(__file__).resolve().parents[1]
    config = Config(str(api_root / "alembic.ini"))
    config.set_main_option("script_location", str(api_root / "migrations"))
    config.attributes["connection"] = connection
    return config


def _type_shape(column_type: Any) -> tuple[str, int | None, bool | None]:
    if isinstance(column_type, DateTime):
        # SQLite reflection cannot retain timezone metadata, so it is not a safe
        # discriminator for recognizing a cross-dialect historical schema.
        return ("datetime", None, None)
    if isinstance(column_type, Text):
        return ("text", None, None)
    if isinstance(column_type, String):
        return ("string", column_type.length, None)
    if isinstance(column_type, Integer):
        return ("integer", None, None)
    if isinstance(column_type, Float):
        return ("float", None, None)
    return (column_type.__class__.__name__.lower(), None, None)


def _default_shape(value: Any) -> str | None:
    if value is None:
        return None
    rendered = str(getattr(value, "arg", value)).strip()
    while rendered.startswith("(") and rendered.endswith(")"):
        rendered = rendered[1:-1].strip()
    without_cast = rendered.split("::", maxsplit=1)[0].strip()
    if without_cast.strip("'\"") == "[]":
        return "empty-json-array"
    return rendered


def _check_shape(value: Any) -> str:
    return " ".join(str(value).strip().split())


def _metadata_shape(metadata: MetaData) -> SchemaShape:
    shape: SchemaShape = {}
    for table in metadata.sorted_tables:
        columns = []
        for column in table.columns:
            type_name, length, timezone = _type_shape(column.type)
            columns.append(
                (
                    column.name,
                    type_name,
                    length,
                    timezone,
                    column.nullable,
                    _default_shape(column.server_default),
                )
            )
        foreign_keys = sorted(
            (
                tuple(element.parent.name for element in constraint.elements),
                constraint.elements[0].column.table.name,
                tuple(element.column.name for element in constraint.elements),
            )
            for constraint in table.constraints
            if isinstance(constraint, ForeignKeyConstraint)
        )
        unique_constraints = sorted(
            (constraint.name, tuple(column.name for column in constraint.columns))
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        )
        check_constraints = sorted(
            (constraint.name or "", _check_shape(constraint.sqltext))
            for constraint in table.constraints
            if isinstance(constraint, CheckConstraint)
        )
        indexes = sorted(
            (index.name, tuple(column.name for column in index.columns), index.unique)
            for index in table.indexes
        )
        shape[table.name] = TableShape(
            columns=tuple(sorted(columns)),
            primary_key=tuple(column.name for column in table.primary_key.columns),
            foreign_keys=tuple(foreign_keys),
            unique_constraints=tuple(unique_constraints),
            check_constraints=tuple(check_constraints),
            indexes=tuple(indexes),
        )
    return shape


def _database_shape(connection: Connection, table_names: set[str]) -> SchemaShape:
    inspector = inspect(connection)
    shape: SchemaShape = {}
    for table_name in sorted(table_names):
        columns = []
        for column in inspector.get_columns(table_name):
            type_name, length, timezone = _type_shape(column["type"])
            columns.append(
                (
                    column["name"],
                    type_name,
                    length,
                    timezone,
                    column["nullable"],
                    _default_shape(column.get("default")),
                )
            )
        foreign_keys = sorted(
            (
                tuple(constraint["constrained_columns"]),
                constraint["referred_table"],
                tuple(constraint["referred_columns"]),
            )
            for constraint in inspector.get_foreign_keys(table_name)
        )
        unique_constraints = sorted(
            (constraint["name"], tuple(constraint["column_names"]))
            for constraint in inspector.get_unique_constraints(table_name)
        )
        check_constraints = sorted(
            (
                constraint.get("name") or "",
                _check_shape(constraint.get("sqltext", "")),
            )
            for constraint in inspector.get_check_constraints(table_name)
        )
        indexes = sorted(
            (
                index["name"],
                tuple(index["column_names"]),
                bool(index["unique"]),
            )
            for index in inspector.get_indexes(table_name)
            if not index.get("duplicates_constraint")
        )
        primary_key = inspector.get_pk_constraint(table_name)
        shape[table_name] = TableShape(
            columns=tuple(sorted(columns)),
            primary_key=tuple(primary_key["constrained_columns"]),
            foreign_keys=tuple(foreign_keys),
            unique_constraints=tuple(unique_constraints),
            check_constraints=tuple(check_constraints),
            indexes=tuple(indexes),
        )
    return shape


def _legacy_shape(head_shape: SchemaShape) -> SchemaShape:
    legacy_shape = dict(head_shape)
    analysis = head_shape["analyses"]
    columns = []
    for column in analysis.columns:
        if column[0] == "policy_evidence_json":
            continue
        if column[0] == "legacy_citations_json":
            column = ("citations_json", *column[1:])
        columns.append(column)
    legacy_shape["analyses"] = TableShape(
        columns=tuple(sorted(columns)),
        primary_key=analysis.primary_key,
        foreign_keys=analysis.foreign_keys,
        unique_constraints=analysis.unique_constraints,
        check_constraints=analysis.check_constraints,
        indexes=analysis.indexes,
    )
    return legacy_shape


def _schema_difference(actual: SchemaShape, expected: SchemaShape) -> str:
    details: list[str] = []
    actual_tables = set(actual)
    expected_tables = set(expected)
    missing_tables = sorted(expected_tables - actual_tables)
    unexpected_tables = sorted(actual_tables - expected_tables)
    if missing_tables:
        details.append(f"missing tables: {', '.join(missing_tables)}")
    if unexpected_tables:
        details.append(f"unexpected tables: {', '.join(unexpected_tables)}")
    for table_name in sorted(actual_tables & expected_tables):
        actual_table = actual[table_name]
        expected_table = expected[table_name]
        actual_columns = {column[0]: column[1:] for column in actual_table.columns}
        expected_columns = {column[0]: column[1:] for column in expected_table.columns}
        missing_columns = sorted(set(expected_columns) - set(actual_columns))
        unexpected_columns = sorted(set(actual_columns) - set(expected_columns))
        changed_columns = sorted(
            name
            for name in set(actual_columns) & set(expected_columns)
            if actual_columns[name] != expected_columns[name]
        )
        if missing_columns:
            details.append(f"{table_name} missing columns: {', '.join(missing_columns)}")
        if unexpected_columns:
            details.append(f"{table_name} unexpected columns: {', '.join(unexpected_columns)}")
        if changed_columns:
            details.append(f"{table_name} incompatible columns: {', '.join(changed_columns)}")
        if actual_table.primary_key != expected_table.primary_key:
            details.append(f"{table_name} primary key differs")
        if actual_table.foreign_keys != expected_table.foreign_keys:
            details.append(f"{table_name} foreign keys differ")
        if actual_table.unique_constraints != expected_table.unique_constraints:
            details.append(f"{table_name} unique constraints differ")
        if actual_table.check_constraints != expected_table.check_constraints:
            details.append(f"{table_name} check constraints differ")
        if actual_table.indexes != expected_table.indexes:
            details.append(f"{table_name} indexes differ")
    return "; ".join(details) or "schema structures differ"


def _prepare_connection(connection: Connection) -> None:
    config = _alembic_config(connection)
    script = ScriptDirectory.from_config(config)
    if script.get_current_head() is None:
        raise SchemaPreparationError("Alembic migration history has no single head revision")

    inspector = inspect(connection)
    all_tables = set(inspector.get_table_names())
    business_tables = all_tables - {ALEMBIC_VERSION_TABLE}

    if ALEMBIC_VERSION_TABLE in all_tables:
        try:
            current_revisions = MigrationContext.configure(connection).get_current_heads()
        except Exception as exc:
            raise SchemaPreparationError(
                "The Alembic version table is unreadable; refusing to modify the database"
            ) from exc
        if current_revisions:
            command.upgrade(config, "head")
            return

    if not business_tables:
        command.upgrade(config, "head")
        return

    actual_shape = _database_shape(connection, business_tables)
    head_shape = _metadata_shape(Base.metadata)
    legacy_shape = _legacy_shape(head_shape)
    if actual_shape == legacy_shape:
        command.stamp(config, PUBLISHED_BASELINE_REVISION)
        command.upgrade(config, "head")
        return
    if actual_shape == head_shape:
        # The model fingerprint proves table shape, not non-table controls such
        # as PostgreSQL triggers. Stamp only through the last shape revision so
        # every recognized database executes later control migrations.
        command.stamp(config, CURRENT_SCHEMA_SHAPE_REVISION)
        command.upgrade(config, "head")
        return

    legacy_difference = _schema_difference(actual_shape, legacy_shape)
    head_difference = _schema_difference(actual_shape, head_shape)
    raise SchemaPreparationError(
        "Unrecognized unversioned database schema; refusing to stamp or modify it. "
        f"Legacy v0.3.0 mismatch: {legacy_difference}. "
        f"Current-head mismatch: {head_difference}."
    )


def prepare_schema(engine: Engine) -> None:
    """Create or migrate a database without guessing the revision of existing data."""
    with engine.connect() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA busy_timeout = 30000")
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            connection.begin()
        if connection.dialect.name == "postgresql":
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK_ID,))
        try:
            _prepare_connection(connection)
        except Exception:
            connection.rollback()
            raise
        else:
            connection.commit()
