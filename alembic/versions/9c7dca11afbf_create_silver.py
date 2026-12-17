"""create silver

Crée le schéma silver et ses tables (modèle 3FN, traçabilité, journaux).
Ne modifie AUCUNE table du schéma bronze : on ajoute seulement des FK qui pointent vers lui.

Revision ID: 9c7dca11afbf
Revises: be634e84331f
Create Date: 2026-12-11 14:57:53.334563

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9c7dca11afbf'
down_revision: Union[str, Sequence[str], None] = 'be634e84331f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "silver"

INCIDENT_TYPES = (
    "surchauffe", "baisse_pression", "vibration", "bruit_mecanique", "surconsommation",
    "blocage_mecanique", "alarme_capteur", "arret_urgence", "defaut_qualite",
)


def _source_link(table: str, bronze_table: str, cible_col: sa.Column, cible_ref: str) -> None:
    """Table *_source : adresse Bronze (batch_id, source_record_index) + checksum + run."""
    op.create_table(
        table,
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("source_record_index", sa.Integer(), nullable=False),
        sa.Column("row_checksum", sa.CHAR(64), nullable=False),
        sa.Column("silver_run_id", sa.Uuid(), nullable=False),
        cible_col,
        sa.PrimaryKeyConstraint("batch_id", "source_record_index"),
        sa.ForeignKeyConstraint(
            ["batch_id", "source_record_index"],
            [f"bronze.{bronze_table}.batch_id", f"bronze.{bronze_table}.source_record_index"],
            name=f"fk_{bronze_table}_source_bronze",
        ),
        sa.ForeignKeyConstraint(["silver_run_id"], [f"{S}.build_run.silver_run_id"]),
        sa.ForeignKeyConstraint([cible_col.name], [cible_ref]),
        schema=S,
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {S}")

    # ------------------------------------------------------------------ #
    # Entités
    # ------------------------------------------------------------------ #
    op.create_table(
        "machine",
        sa.Column("machine_code", sa.String(16), nullable=False),
        sa.Column("commissioning_date", sa.Date(), nullable=False),
        sa.Column("max_daily_capacity", sa.Integer(), nullable=False),
        sa.Column("max_hourly_capacity_pieces", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(32), nullable=False),
        sa.Column("production_line", sa.String(16), nullable=False),
        sa.Column("location", sa.String(16), nullable=False),
        sa.Column("criticality", sa.String(8), nullable=False),
        sa.PrimaryKeyConstraint("machine_code"),
        sa.CheckConstraint("max_daily_capacity > 0", name="ck_machine_daily_capacity_pos"),
        sa.CheckConstraint("max_hourly_capacity_pieces > 0", name="ck_machine_hourly_capacity_pos"),
        sa.CheckConstraint("criticality IN ('LOW', 'MEDIUM', 'HIGH')", name="ck_machine_criticality"),
        schema=S,
    )

    op.create_table(
        "operator",
        sa.Column("operator_id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("operator_name", sa.String(64), nullable=False),
        sa.Column("operator_badge", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("operator_id"),
        sa.UniqueConstraint("operator_name"),
        schema=S,
    )

    op.create_table(
        "maintenance_action",
        sa.Column("action_type", sa.String(32), nullable=False),
        sa.Column("maintenance_type", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("action_type"),
        sa.CheckConstraint("maintenance_type IN ('proactive', 'reactive')", name="ck_maintenance_action_type"),
        schema=S,
    )

    op.create_table(
        "telemetry",
        sa.Column("telemetry_id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("machine_code", sa.String(16), nullable=False),
        sa.Column("observed_at_local", sa.DateTime(timezone=False), nullable=False),
        sa.Column("temperature_c", sa.Numeric(10, 3), nullable=True),
        sa.Column("pressure_bar", sa.Numeric(10, 3), nullable=True),
        sa.Column("voltage_mean_v", sa.Numeric(10, 3), nullable=True),
        sa.Column("rotation_mean_rpm", sa.Numeric(10, 3), nullable=True),
        sa.Column("pieces_produced", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("telemetry_id"),
        sa.ForeignKeyConstraint(["machine_code"], [f"{S}.machine.machine_code"]),
        schema=S,
    )
    op.create_index(op.f("ix_silver_telemetry_machine_code"), "telemetry", ["machine_code"], schema=S)

    op.create_table(
        "incident",
        sa.Column("incident_id", sa.String(16), nullable=False),
        sa.Column("machine_code", sa.String(16), nullable=False),
        sa.Column("occurred_at_local", sa.DateTime(timezone=False), nullable=False),
        sa.Column("severity", sa.SmallInteger(), nullable=False),
        sa.Column("shift", sa.String(16), nullable=False),
        sa.Column("operator_id", sa.Integer(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("incident_id"),
        sa.ForeignKeyConstraint(["machine_code"], [f"{S}.machine.machine_code"]),
        sa.ForeignKeyConstraint(["operator_id"], [f"{S}.operator.operator_id"]),
        sa.CheckConstraint("severity BETWEEN 1 AND 5", name="ck_incident_severity"),
        schema=S,
    )
    op.create_index(op.f("ix_silver_incident_machine_code"), "incident", ["machine_code"], schema=S)

    op.create_table(
        "incident_type",
        sa.Column("incident_id", sa.String(16), nullable=False),
        sa.Column("type_code", sa.String(32), nullable=False),
        sa.PrimaryKeyConstraint("incident_id", "type_code"),
        sa.ForeignKeyConstraint(["incident_id"], [f"{S}.incident.incident_id"]),
        sa.CheckConstraint(
            "type_code IN (" + ", ".join(f"'{t}'" for t in INCIDENT_TYPES) + ")",
            name="ck_incident_type_code",
        ),
        schema=S,
    )

    op.create_table(
        "maintenance",
        sa.Column("maintenance_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("machine_code", sa.String(16), nullable=False),
        sa.Column("maintenance_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action_type", sa.String(32), nullable=False),
        sa.Column("component", sa.String(64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("related_incident_id", sa.String(16), nullable=True),  # pas de FK : à confirmer
        sa.Column("duration_hours", sa.Numeric(6, 2), nullable=False),
        sa.PrimaryKeyConstraint("maintenance_id"),
        sa.ForeignKeyConstraint(["machine_code"], [f"{S}.machine.machine_code"]),
        sa.ForeignKeyConstraint(["action_type"], [f"{S}.maintenance_action.action_type"]),
        sa.CheckConstraint("duration_hours > 0", name="ck_maintenance_duration_pos"),
        schema=S,
    )
    op.create_index(op.f("ix_silver_maintenance_machine_code"), "maintenance", ["machine_code"], schema=S)

    # ------------------------------------------------------------------ #
    # Traçabilité
    # ------------------------------------------------------------------ #
    op.create_table(
        "build_run",
        sa.Column("silver_run_id", sa.Uuid(), nullable=False),
        sa.Column("bronze_batch_id", sa.Uuid(), nullable=False),
        sa.Column("rules_version", sa.String(32), nullable=False),
        sa.Column("code_version", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("silver_run_id"),
        sa.ForeignKeyConstraint(["bronze_batch_id"], ["bronze.ingestion_batch.batch_id"]),
        schema=S,
    )

    _source_link("machine_source", "machine",
                 sa.Column("machine_code", sa.String(16), nullable=False), f"{S}.machine.machine_code")
    _source_link("telemetry_source", "telemetry",
                 sa.Column("telemetry_id", sa.Integer(), nullable=False), f"{S}.telemetry.telemetry_id")
    op.create_index(op.f("ix_silver_telemetry_source_telemetry_id"), "telemetry_source", ["telemetry_id"], schema=S)
    _source_link("incident_source", "releves_incidents",
                 sa.Column("incident_id", sa.String(16), nullable=False), f"{S}.incident.incident_id")
    _source_link("maintenance_source", "maintenance",
                 sa.Column("maintenance_id", sa.Integer(), nullable=False), f"{S}.maintenance.maintenance_id")

    # ------------------------------------------------------------------ #
    # Journaux
    # ------------------------------------------------------------------ #
    op.create_table(
        "transformation_log",
        sa.Column("log_id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("silver_run_id", sa.Uuid(), nullable=False),
        sa.Column("rule_id", sa.String(64), nullable=False),
        sa.Column("rule_version", sa.String(16), nullable=False),
        sa.Column("source_table", sa.String(64), nullable=False),
        sa.Column("source_column", sa.String(64), nullable=True),
        sa.Column("target_table", sa.String(64), nullable=False),
        sa.Column("target_column", sa.String(64), nullable=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("rows_in", sa.Integer(), nullable=False),
        sa.Column("rows_changed", sa.Integer(), nullable=False),
        sa.Column("rows_failed", sa.Integer(), nullable=False),
        sa.Column("example_before", sa.Text(), nullable=True),
        sa.Column("example_after", sa.Text(), nullable=True),
        sa.Column("justification", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("log_id"),
        sa.ForeignKeyConstraint(["silver_run_id"], [f"{S}.build_run.silver_run_id"]),
        schema=S,
    )

    op.create_table(
        "conversion_issue",
        sa.Column("issue_id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("silver_run_id", sa.Uuid(), nullable=False),
        sa.Column("source_table", sa.String(64), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("source_record_index", sa.Integer(), nullable=False),
        sa.Column("source_column", sa.String(64), nullable=False),
        sa.Column("source_value", sa.Text(), nullable=True),
        sa.Column("rule_id", sa.String(64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), server_default="a_examiner", nullable=False),
        sa.PrimaryKeyConstraint("issue_id"),
        sa.ForeignKeyConstraint(["silver_run_id"], [f"{S}.build_run.silver_run_id"]),
        schema=S,
    )

    op.create_table(
        "duplicate_register",
        sa.Column("entry_id", sa.Integer(), sa.Identity(), nullable=False),
        sa.Column("silver_run_id", sa.Uuid(), nullable=False),
        sa.Column("source_table", sa.String(64), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("source_record_index", sa.Integer(), nullable=False),
        sa.Column("row_checksum", sa.CHAR(64), nullable=False),
        sa.Column("group_type", sa.String(16), nullable=False),
        sa.Column("group_key", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("motif", sa.Text(), nullable=False),
        sa.Column("rule_version", sa.String(16), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.PrimaryKeyConstraint("entry_id"),
        sa.ForeignKeyConstraint(["silver_run_id"], [f"{S}.build_run.silver_run_id"]),
        sa.CheckConstraint("group_type IN ('copie_exacte', 'conflit_cle')", name="ck_duplicate_group_type"),
        sa.CheckConstraint(
            "decision IN ('retenu', 'consolide', 'en_attente', 'exclu')", name="ck_duplicate_decision"
        ),
        schema=S,
    )


def downgrade() -> None:
    """Downgrade schema : supprime tout le schéma silver, le Bronze reste intact."""
    op.execute(f"DROP SCHEMA IF EXISTS {S} CASCADE")
