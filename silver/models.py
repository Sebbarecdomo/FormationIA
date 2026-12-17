"""Modèles SQLAlchemy de la couche Silver (schéma PostgreSQL "silver").

Modèle en 3FN : chaque fait est rangé une seule fois, dans la table de l'objet qu'il décrit.

  Entités          machine, telemetry, operator, incident, incident_type,
                   maintenance_action, maintenance
  Traçabilité      build_run (une construction Silver = un lot Bronze lu)
                   *_source  (lien de chaque ligne Silver vers SA ou SES lignes Bronze :
                              batch_id + source_record_index + row_checksum)
  Journaux         transformation_log (une ligne par règle appliquée, avec comptages)
                   conversion_issue   (une ligne par valeur Bronze non convertible)
                   duplicate_register (une ligne par ligne Bronze concernée par un doublon)

Aucune imputation ici : une valeur absente reste NULL.
Les tables sont créées par Alembic : ne jamais appeler Base.metadata.create_all().
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from bronze.models import Base  # même Base que le Bronze, pour qu'Alembic voie tout

SILVER_SCHEMA = "silver"

INCIDENT_TYPES = (
    "surchauffe",
    "baisse_pression",
    "vibration",
    "bruit_mecanique",
    "surconsommation",
    "blocage_mecanique",
    "alarme_capteur",
    "arret_urgence",
    "defaut_qualite",
)


# =========================================================================== #
# Entités
# =========================================================================== #
class Machine(Base):
    """Une ligne = une machine du référentiel."""

    __tablename__ = "machine"
    __table_args__ = (
        CheckConstraint("max_daily_capacity > 0", name="ck_machine_daily_capacity_pos"),
        CheckConstraint("max_hourly_capacity_pieces > 0", name="ck_machine_hourly_capacity_pos"),
        CheckConstraint("criticality IN ('LOW', 'MEDIUM', 'HIGH')", name="ck_machine_criticality"),
        {"schema": SILVER_SCHEMA},
    )

    machine_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    commissioning_date: Mapped[date] = mapped_column(Date, nullable=False)
    max_daily_capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    max_hourly_capacity_pieces: Mapped[int] = mapped_column(Integer, nullable=False)
    model: Mapped[str] = mapped_column(String(32), nullable=False)
    production_line: Mapped[str] = mapped_column(String(16), nullable=False)
    location: Mapped[str] = mapped_column(String(16), nullable=False)
    criticality: Mapped[str] = mapped_column(String(8), nullable=False)


class Telemetry(Base):
    """Une ligne = une observation typée d'une machine à un instant.

    Clé technique : (machine_code, observed_at_local) N'EST PAS unique dans la source
    (1 340 groupes répétés) : pas de contrainte d'unicité tant que le métier n'a pas décidé.
    Mesures nullables : un capteur absent ne doit pas faire perdre les autres mesures.
    """

    __tablename__ = "telemetry"
    __table_args__ = {"schema": SILVER_SCHEMA}

    telemetry_id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    machine_code: Mapped[str] = mapped_column(
        String(16), ForeignKey(f"{SILVER_SCHEMA}.machine.machine_code"), nullable=False, index=True
    )
    # Heure SANS fuseau dans la source : gardée telle quelle, aucun fuseau inventé.
    observed_at_local: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
    temperature_c: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    pressure_bar: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    voltage_mean_v: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    rotation_mean_rpm: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    pieces_produced: Mapped[int | None] = mapped_column(Integer)


class Operator(Base):
    """Une ligne = un opérateur. DONNÉES PERSONNELLES : accès restreint.

    Dépendance observée : operator_name -> operator_badge (un nom = un seul badge),
    mais PAS l'inverse (5 badges partagés par 2 noms). Le badge n'identifie donc pas
    une personne : clé technique operator_id.
    """

    __tablename__ = "operator"
    __table_args__ = {"schema": SILVER_SCHEMA}

    operator_id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    operator_name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    operator_badge: Mapped[str] = mapped_column(String(16), nullable=False)


class Incident(Base):
    """Une ligne = un incident rapporté (incident_id unique dans la source)."""

    __tablename__ = "incident"
    __table_args__ = (
        CheckConstraint("severity BETWEEN 1 AND 5", name="ck_incident_severity"),
        {"schema": SILVER_SCHEMA},
    )

    incident_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    machine_code: Mapped[str] = mapped_column(
        String(16), ForeignKey(f"{SILVER_SCHEMA}.machine.machine_code"), nullable=False, index=True
    )
    # date + time de la source, fusionnés ; pas de fuseau dans la source.
    occurred_at_local: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
    severity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    shift: Mapped[str] = mapped_column(String(16), nullable=False)
    operator_id: Mapped[int] = mapped_column(
        Integer, ForeignKey(f"{SILVER_SCHEMA}.operator.operator_id"), nullable=False
    )
    comment: Mapped[str | None] = mapped_column(Text)


class IncidentType(Base):
    """Une ligne = un type coché pour un incident (remplace les 9 colonnes type_*).

    1 230 incidents ont 1 type, 15 en ont 2 : groupe répétitif rangé en lignes.
    """

    __tablename__ = "incident_type"
    __table_args__ = (
        CheckConstraint(
            "type_code IN (" + ", ".join(f"'{t}'" for t in INCIDENT_TYPES) + ")",
            name="ck_incident_type_code",
        ),
        {"schema": SILVER_SCHEMA},
    )

    incident_id: Mapped[str] = mapped_column(
        String(16), ForeignKey(f"{SILVER_SCHEMA}.incident.incident_id"), primary_key=True
    )
    type_code: Mapped[str] = mapped_column(String(32), primary_key=True)


class MaintenanceAction(Base):
    """Une ligne = un type d'action et le type de maintenance qu'il implique.

    Dépendance transitive observée : action_type -> maintenance_type
    (changement_programme -> proactive, changement_suite_panne -> reactive).
    """

    __tablename__ = "maintenance_action"
    __table_args__ = (
        CheckConstraint(
            "maintenance_type IN ('proactive', 'reactive')", name="ck_maintenance_action_type"
        ),
        {"schema": SILVER_SCHEMA},
    )

    action_type: Mapped[str] = mapped_column(String(32), primary_key=True)
    maintenance_type: Mapped[str] = mapped_column(String(16), nullable=False)


class Maintenance(Base):
    """Une ligne = une intervention de maintenance."""

    __tablename__ = "maintenance"
    __table_args__ = (
        CheckConstraint("duration_hours > 0", name="ck_maintenance_duration_pos"),
        {"schema": SILVER_SCHEMA},
    )

    maintenance_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    machine_code: Mapped[str] = mapped_column(
        String(16), ForeignKey(f"{SILVER_SCHEMA}.machine.machine_code"), nullable=False, index=True
    )
    # La source porte un décalage explicite (+00) : instant UTC fiable.
    maintenance_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    action_type: Mapped[str] = mapped_column(
        String(32), ForeignKey(f"{SILVER_SCHEMA}.maintenance_action.action_type"), nullable=False
    )
    component: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # PAS de FK vers incident : 24 des 25 liens pointent vers un incident d'une AUTRE machine.
    # Lien conservé tel quel, en attente de confirmation métier.
    related_incident_id: Mapped[str | None] = mapped_column(String(16))
    duration_hours: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)


# =========================================================================== #
# Traçabilité : construction Silver et liens vers le Bronze
# =========================================================================== #
class BuildRun(Base):
    """Une ligne = une construction du Silver à partir d'un lot Bronze choisi."""

    __tablename__ = "build_run"
    __table_args__ = {"schema": SILVER_SCHEMA}

    silver_run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    bronze_batch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("bronze.ingestion_batch.batch_id"), nullable=False
    )
    rules_version: Mapped[str] = mapped_column(String(32), nullable=False)
    code_version: Mapped[str | None] = mapped_column(String(64))  # commit git
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False)


class SourceLinkMixin:
    """Colonnes communes aux tables *_source : l'adresse exacte de la ligne Bronze.

    (batch_id, source_record_index) est la clé : une ligne Bronze alimente au plus
    une ligne Silver ; une ligne Silver consolidée peut avoir PLUSIEURS lignes Bronze.
    """

    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_record_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    row_checksum: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    silver_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey(f"{SILVER_SCHEMA}.build_run.silver_run_id"), nullable=False
    )


def _vers_bronze(table: str) -> ForeignKeyConstraint:
    """FK composite vers la ligne Bronze d'origine (garantit qu'elle existe)."""
    return ForeignKeyConstraint(
        ["batch_id", "source_record_index"],
        [f"bronze.{table}.batch_id", f"bronze.{table}.source_record_index"],
        name=f"fk_{table}_source_bronze",
    )


class MachineSource(SourceLinkMixin, Base):
    __tablename__ = "machine_source"
    __table_args__ = (_vers_bronze("machine"), {"schema": SILVER_SCHEMA})

    machine_code: Mapped[str] = mapped_column(
        String(16), ForeignKey(f"{SILVER_SCHEMA}.machine.machine_code"), nullable=False
    )


class TelemetrySource(SourceLinkMixin, Base):
    __tablename__ = "telemetry_source"
    __table_args__ = (_vers_bronze("telemetry"), {"schema": SILVER_SCHEMA})

    telemetry_id: Mapped[int] = mapped_column(
        Integer, ForeignKey(f"{SILVER_SCHEMA}.telemetry.telemetry_id"), nullable=False, index=True
    )


class IncidentSource(SourceLinkMixin, Base):
    __tablename__ = "incident_source"
    __table_args__ = (_vers_bronze("releves_incidents"), {"schema": SILVER_SCHEMA})

    incident_id: Mapped[str] = mapped_column(
        String(16), ForeignKey(f"{SILVER_SCHEMA}.incident.incident_id"), nullable=False
    )


class MaintenanceSource(SourceLinkMixin, Base):
    __tablename__ = "maintenance_source"
    __table_args__ = (_vers_bronze("maintenance"), {"schema": SILVER_SCHEMA})

    maintenance_id: Mapped[int] = mapped_column(
        Integer, ForeignKey(f"{SILVER_SCHEMA}.maintenance.maintenance_id"), nullable=False
    )


# =========================================================================== #
# Journaux : transformations, échecs de conversion, doublons
# =========================================================================== #
class TransformationLog(Base):
    """Une ligne = une règle appliquée pendant une construction, avec ses comptages."""

    __tablename__ = "transformation_log"
    __table_args__ = {"schema": SILVER_SCHEMA}

    log_id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    silver_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey(f"{SILVER_SCHEMA}.build_run.silver_run_id"), nullable=False
    )
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(16), nullable=False)
    source_table: Mapped[str] = mapped_column(String(64), nullable=False)
    source_column: Mapped[str | None] = mapped_column(String(64))
    target_table: Mapped[str] = mapped_column(String(64), nullable=False)
    target_column: Mapped[str | None] = mapped_column(String(64))
    # conversion_type, vide_vers_null, renommage, fusion, pivot, exclusion...
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    rows_in: Mapped[int] = mapped_column(Integer, nullable=False)
    rows_changed: Mapped[int] = mapped_column(Integer, nullable=False)
    rows_failed: Mapped[int] = mapped_column(Integer, nullable=False)
    example_before: Mapped[str | None] = mapped_column(Text)
    example_after: Mapped[str | None] = mapped_column(Text)
    justification: Mapped[str] = mapped_column(Text, nullable=False)


class ConversionIssue(Base):
    """Une ligne = une valeur Bronze qui n'a pas pu être convertie (jamais remplacée par 0)."""

    __tablename__ = "conversion_issue"
    __table_args__ = {"schema": SILVER_SCHEMA}

    issue_id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    silver_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey(f"{SILVER_SCHEMA}.build_run.silver_run_id"), nullable=False
    )
    source_table: Mapped[str] = mapped_column(String(64), nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_record_index: Mapped[int] = mapped_column(Integer, nullable=False)
    source_column: Mapped[str] = mapped_column(String(64), nullable=False)
    source_value: Mapped[str | None] = mapped_column(Text)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="a_examiner")


class DuplicateRegister(Base):
    """Une ligne = une ligne Bronze concernée par un doublon, avec la décision et son motif.

    group_type : copie_exacte (même checksum, ex. lot réingéré) ou conflit_cle
                 (même clé métier, valeurs différentes, ex. même machine et même heure).
    decision   : retenu, consolide, en_attente, exclu.
    """

    __tablename__ = "duplicate_register"
    __table_args__ = (
        CheckConstraint(
            "group_type IN ('copie_exacte', 'conflit_cle')", name="ck_duplicate_group_type"
        ),
        CheckConstraint(
            "decision IN ('retenu', 'consolide', 'en_attente', 'exclu')",
            name="ck_duplicate_decision",
        ),
        {"schema": SILVER_SCHEMA},
    )

    entry_id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    silver_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey(f"{SILVER_SCHEMA}.build_run.silver_run_id"), nullable=False
    )
    source_table: Mapped[str] = mapped_column(String(64), nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    source_record_index: Mapped[int] = mapped_column(Integer, nullable=False)
    row_checksum: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    group_type: Mapped[str] = mapped_column(String(16), nullable=False)
    group_key: Mapped[str] = mapped_column(Text, nullable=False)  # ex. "MACH-01|2025-06-01 00:00:00"
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    motif: Mapped[str] = mapped_column(Text, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(16), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String(64))
