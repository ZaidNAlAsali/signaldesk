import asyncio
import json
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, MetaData, inspect, text
from sqlalchemy.orm import Session

import signaldesk.main as main_module
from signaldesk.database import Base, make_engine
from signaldesk.models import Analysis, AuditEvent, Case, Decision, Policy
from signaldesk.schema import (
    CURRENT_SCHEMA_SHAPE_REVISION,
    PUBLISHED_BASELINE_REVISION,
    SchemaPreparationError,
    _alembic_config,
    prepare_schema,
)

HEAD_REVISION = "c7a1e5d4f2b9"  # pragma: allowlist secret


def _revision(engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def test_lifespan_uses_safe_schema_preparation(monkeypatch) -> None:
    prepared_engines = []
    monkeypatch.setattr(main_module.settings, "auto_create_schema", True)
    monkeypatch.setattr(main_module.settings, "seed_demo_data", False)
    monkeypatch.setattr(main_module, "prepare_schema", prepared_engines.append)

    async def exercise_lifespan() -> None:
        async with main_module.lifespan(main_module.app):
            pass

    asyncio.run(exercise_lifespan())

    assert prepared_engines == [main_module.engine]


def _create_legacy_quick_start_schema(engine) -> None:
    """Reproduce v0.3.0 Base.metadata.create_all from the current one-column delta."""
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE analyses RENAME COLUMN legacy_citations_json TO citations_json"))
        connection.execute(text("ALTER TABLE analyses DROP COLUMN policy_evidence_json"))


def _insert_legacy_rows(engine) -> str:
    legacy_citations = json.dumps(
        [{"policy_id": "legacy-policy", "title": "Legacy citation", "excerpt": "Keep me"}]
    )
    timestamp = "2026-07-11 09:30:00"
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO cases "
                "(id, reference, title, description, requester, language, category, priority, "
                "status, created_at, updated_at) VALUES "
                "(:id, :reference, :title, :description, :requester, :language, :category, "
                ":priority, :status, :created_at, :updated_at)"
            ),
            {
                "id": "legacy-case",
                "reference": "SIG-LEGACY-001",
                "title": "Legacy case",
                "description": "Created by the documented local quick-start.",
                "requester": "Legacy User",
                "language": "en",
                "category": "access",
                "priority": "high",
                "status": "approved",
                "created_at": timestamp,
                "updated_at": timestamp,
            },
        )
        connection.execute(
            text(
                "INSERT INTO policies "
                "(id, slug, title, category, language, content, created_at) VALUES "
                "(:id, :slug, :title, :category, :language, :content, :created_at)"
            ),
            {
                "id": "legacy-policy",
                "slug": "legacy-policy",
                "title": "Legacy policy",
                "category": "access",
                "language": "en",
                "content": "Preserve historical policy rows.",
                "created_at": timestamp,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analyses "
                "(id, case_id, provider, summary, category, priority, risk_score, confidence, "
                "rationale, recommended_action, citations_json, redactions_json, created_at) "
                "VALUES (:id, :case_id, :provider, :summary, :category, :priority, :risk_score, "
                ":confidence, :rationale, :recommended_action, :citations_json, "
                ":redactions_json, :created_at)"
            ),
            {
                "id": "legacy-analysis",
                "case_id": "legacy-case",
                "provider": "demo",
                "summary": "Historical analysis",
                "category": "access",
                "priority": "high",
                "risk_score": 72,
                "confidence": 0.88,
                "rationale": "Historical rationale",
                "recommended_action": "Review access",
                "citations_json": legacy_citations,
                "redactions_json": "[]",
                "created_at": timestamp,
            },
        )
        connection.execute(
            text(
                "INSERT INTO decisions (id, case_id, action, actor, note, created_at) "
                "VALUES (:id, :case_id, :action, :actor, :note, :created_at)"
            ),
            {
                "id": "legacy-decision",
                "case_id": "legacy-case",
                "action": "approve",
                "actor": "Legacy Reviewer",
                "note": "Historical decision",
                "created_at": timestamp,
            },
        )
        connection.execute(
            text(
                "INSERT INTO audit_events "
                "(id, case_id, sequence, event_type, actor, payload_json, previous_hash, "
                "event_hash, created_at) VALUES (:id, :case_id, :sequence, :event_type, "
                ":actor, :payload_json, :previous_hash, :event_hash, :created_at)"
            ),
            {
                "id": "legacy-audit",
                "case_id": "legacy-case",
                "sequence": 1,
                "event_type": "case.created",
                "actor": "Legacy User",
                "payload_json": '{"reference":"SIG-LEGACY-001"}',
                "previous_hash": "",
                "event_hash": "a" * 64,
                "created_at": timestamp,
            },
        )
    return legacy_citations


def _assert_legacy_rows_preserved(engine, legacy_citations: str) -> None:
    with Session(engine) as session:
        case = session.get(Case, "legacy-case")
        analysis = session.get(Analysis, "legacy-analysis")
        assert case is not None and case.reference == "SIG-LEGACY-001"
        assert analysis is not None
        assert analysis.legacy_citations_json == legacy_citations
        assert analysis.policy_evidence_json == "[]"
        assert session.get(Decision, "legacy-decision").note == "Historical decision"
        assert session.get(Policy, "legacy-policy").content == "Preserve historical policy rows."
        assert session.get(AuditEvent, "legacy-audit").event_hash == "a" * 64


def test_prepare_schema_upgrades_unversioned_legacy_and_is_idempotent(tmp_path, monkeypatch) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    _create_legacy_quick_start_schema(engine)
    legacy_citations = _insert_legacy_rows(engine)
    stamped_revisions = []
    real_stamp = command.stamp

    def record_stamp(config, revision) -> None:
        stamped_revisions.append(revision)
        real_stamp(config, revision)

    monkeypatch.setattr(command, "stamp", record_stamp)

    prepare_schema(engine)

    assert stamped_revisions == [PUBLISHED_BASELINE_REVISION]
    assert _revision(engine) == HEAD_REVISION
    _assert_legacy_rows_preserved(engine, legacy_citations)

    prepare_schema(engine)

    assert _revision(engine) == HEAD_REVISION
    _assert_legacy_rows_preserved(engine, legacy_citations)
    engine.dispose()


def test_prepare_schema_creates_empty_database_at_head(tmp_path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'empty.db'}")

    prepare_schema(engine)

    assert _revision(engine) == HEAD_REVISION
    assert set(inspect(engine).get_table_names()) == {
        "alembic_version",
        "analyses",
        "audit_events",
        "cases",
        "decisions",
        "policies",
    }
    engine.dispose()


def test_prepare_schema_runs_controls_for_recognized_unversioned_head(tmp_path, monkeypatch) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'head.db'}")
    Base.metadata.create_all(engine)
    stamped_revisions = []
    upgraded_revisions = []
    real_stamp = command.stamp
    real_upgrade = command.upgrade

    def record_stamp(config, revision) -> None:
        stamped_revisions.append(revision)
        real_stamp(config, revision)

    def record_upgrade(config, revision) -> None:
        upgraded_revisions.append(revision)
        real_upgrade(config, revision)

    monkeypatch.setattr(command, "stamp", record_stamp)
    monkeypatch.setattr(command, "upgrade", record_upgrade)

    prepare_schema(engine)

    assert stamped_revisions == [CURRENT_SCHEMA_SHAPE_REVISION]
    assert upgraded_revisions == ["head"]
    assert _revision(engine) == HEAD_REVISION
    engine.dispose()


def test_append_only_control_revision_graph_and_postgresql_sql(tmp_path, monkeypatch) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'revision.db'}")
    with engine.connect() as connection:
        script = ScriptDirectory.from_config(_alembic_config(connection))
        assert script.get_current_head() == HEAD_REVISION
        revision = script.get_revision(HEAD_REVISION)

    assert revision.down_revision == CURRENT_SCHEMA_SHAPE_REVISION
    statements = []
    fake_op = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        execute=statements.append,
    )
    monkeypatch.setattr(revision.module, "op", fake_op)

    revision.module.upgrade()

    assert len(statements) == 2
    function_sql, trigger_sql = (" ".join(statement.split()) for statement in statements)
    assert "CREATE OR REPLACE FUNCTION prevent_audit_event_mutation()" in function_sql
    assert "RAISE EXCEPTION 'audit_events is append-only'" in function_sql
    assert "FROM pg_trigger" in trigger_sql
    assert "tgrelid = 'audit_events'::regclass" in trigger_sql
    assert "tgname = 'audit_events_append_only'" in trigger_sql
    assert "NOT tgisinternal" in trigger_sql
    assert "CREATE TRIGGER audit_events_append_only" in trigger_sql
    engine.dispose()


def test_append_only_control_revision_is_sqlite_no_op(tmp_path, monkeypatch) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'revision.db'}")
    with engine.connect() as connection:
        revision = ScriptDirectory.from_config(_alembic_config(connection)).get_revision(HEAD_REVISION)
    statements = []
    fake_op = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
        execute=statements.append,
    )
    monkeypatch.setattr(revision.module, "op", fake_op)

    revision.module.upgrade()

    assert statements == []
    engine.dispose()


def test_prepare_schema_upgrades_already_versioned_database(tmp_path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'versioned.db'}")
    with engine.begin() as connection:
        command.upgrade(_alembic_config(connection), PUBLISHED_BASELINE_REVISION)
    assert _revision(engine) == PUBLISHED_BASELINE_REVISION

    prepare_schema(engine)

    assert _revision(engine) == HEAD_REVISION
    assert {column["name"] for column in inspect(engine).get_columns("analyses")} >= {
        "legacy_citations_json",
        "policy_evidence_json",
    }
    engine.dispose()


def test_prepare_schema_rejects_unrecognized_schema_without_writes(tmp_path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'unknown.db'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE cases (id VARCHAR(36) PRIMARY KEY, mystery TEXT)"))

    with pytest.raises(SchemaPreparationError) as exc_info:
        prepare_schema(engine)

    message = str(exc_info.value)
    assert "Unrecognized unversioned database schema; refusing to stamp or modify it" in message
    assert "missing tables: analyses, audit_events, decisions, policies" in message
    assert "cases unexpected columns: mystery" in message
    assert set(inspect(engine).get_table_names()) == {"cases"}
    engine.dispose()


def test_prepare_schema_rejects_unversioned_head_with_extra_check_without_writes(tmp_path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'incompatible-check.db'}")
    incompatible_metadata = MetaData()
    for table in Base.metadata.sorted_tables:
        table.to_metadata(incompatible_metadata)
    incompatible_metadata.tables["cases"].append_constraint(
        CheckConstraint("status <> 'blocked'", name="ck_cases_status_compatibility")
    )
    incompatible_metadata.create_all(engine)

    with pytest.raises(SchemaPreparationError) as exc_info:
        prepare_schema(engine)

    assert "cases check constraints differ" in str(exc_info.value)
    assert "alembic_version" not in inspect(engine).get_table_names()
    engine.dispose()
