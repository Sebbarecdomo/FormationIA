"""Modèles SQLAlchemy 2.x de la couche Bronze (schéma PostgreSQL "bronze").

Convention : pour chaque colonne source <nom> :
  - <nom>               TEXT NULL      valeur d'origine, jamais convertie
  - <nom>__orthogonal   TEXT NOT NULL  statut de contrôle orthogonal
  - <nom>__semantic     TEXT NOT NULL  statut de contrôle sémantique

Les tables sont créées par Alembic : ne jamais appeler Base.metadata.create_all().
"""

import datetime as dt  # pas "from datetime import datetime" : la colonne s'appelle "datetime"
import uuid
from decimal import Decimal

from sqlalchemy import CHAR, DateTime, ForeignKey, Integer, Numeric, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

BRONZE_SCHEMA = "bronze"


class Base(DeclarativeBase):
    pass


# --------------------------------------------------------------------------- #
# Lot d'ingestion
# --------------------------------------------------------------------------- #
class IngestionBatch(Base):
    __tablename__ = "ingestion_batch"
    __table_args__ = {"schema": BRONZE_SCHEMA}

    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    datetime: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_duration: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    sources_summary: Mapped[str | None] = mapped_column(Text, nullable=True)


# --------------------------------------------------------------------------- #
# Colonnes techniques communes aux 4 tables source
# --------------------------------------------------------------------------- #
class TechnicalColumnsMixin:
    batch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey(f"{BRONZE_SCHEMA}.ingestion_batch.batch_id"),
        primary_key=True,
    )
    source_record_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    row_checksum: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    completeness_ratio: Mapped[Decimal] = mapped_column(Numeric(6, 5), nullable=False)


# --------------------------------------------------------------------------- #
# bronze.telemetry : 7 colonnes source
# --------------------------------------------------------------------------- #
class Telemetry(TechnicalColumnsMixin, Base):
    __tablename__ = "telemetry"
    __table_args__ = {"schema": BRONZE_SCHEMA}

    machine_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    machine_id__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    machine_id__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    timestamp: Mapped[str | None] = mapped_column(Text, nullable=True)
    timestamp__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    timestamp__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    temperature_c: Mapped[str | None] = mapped_column(Text, nullable=True)
    temperature_c__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    temperature_c__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    pressure_bar: Mapped[str | None] = mapped_column(Text, nullable=True)
    pressure_bar__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    pressure_bar__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    voltage_mean_v: Mapped[str | None] = mapped_column(Text, nullable=True)
    voltage_mean_v__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    voltage_mean_v__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    rotation_mean_rpm: Mapped[str | None] = mapped_column(Text, nullable=True)
    rotation_mean_rpm__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    rotation_mean_rpm__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    pieces_produced: Mapped[str | None] = mapped_column(Text, nullable=True)
    pieces_produced__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    pieces_produced__semantic: Mapped[str] = mapped_column(Text, nullable=False)


# --------------------------------------------------------------------------- #
# bronze.releves_incidents : 18 colonnes source
# --------------------------------------------------------------------------- #
class ReleveIncident(TechnicalColumnsMixin, Base):
    __tablename__ = "releves_incidents"
    __table_args__ = {"schema": BRONZE_SCHEMA}

    incident_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    incident_id__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    incident_id__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    date: Mapped[str | None] = mapped_column(Text, nullable=True)
    date__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    date__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    time: Mapped[str | None] = mapped_column(Text, nullable=True)
    time__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    time__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    operator_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    operator_name__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    operator_name__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    machine_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    machine_id__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    machine_id__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    severity: Mapped[str | None] = mapped_column(Text, nullable=True)
    severity__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    severity__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    operator_badge: Mapped[str | None] = mapped_column(Text, nullable=True)
    operator_badge__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    operator_badge__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    comment__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    shift: Mapped[str | None] = mapped_column(Text, nullable=True)
    shift__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    shift__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_surchauffe: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_surchauffe__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_surchauffe__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_baisse_pression: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_baisse_pression__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_baisse_pression__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_vibration: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_vibration__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_vibration__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_bruit_mecanique: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_bruit_mecanique__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_bruit_mecanique__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_surconsommation: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_surconsommation__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_surconsommation__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_blocage_mecanique: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_blocage_mecanique__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_blocage_mecanique__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_alarme_capteur: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_alarme_capteur__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_alarme_capteur__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_arret_urgence: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_arret_urgence__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_arret_urgence__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    type_defaut_qualite: Mapped[str | None] = mapped_column(Text, nullable=True)
    type_defaut_qualite__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    type_defaut_qualite__semantic: Mapped[str] = mapped_column(Text, nullable=False)


# --------------------------------------------------------------------------- #
# bronze.machine : 8 colonnes source
# --------------------------------------------------------------------------- #
class Machine(TechnicalColumnsMixin, Base):
    __tablename__ = "machine"
    __table_args__ = {"schema": BRONZE_SCHEMA}

    machine_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    machine_code__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    machine_code__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    commissioning_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    commissioning_date__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    commissioning_date__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    max_daily_capacity: Mapped[str | None] = mapped_column(Text, nullable=True)
    max_daily_capacity__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    max_daily_capacity__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    max_hourly_capacity_pieces: Mapped[str | None] = mapped_column(Text, nullable=True)
    max_hourly_capacity_pieces__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    max_hourly_capacity_pieces__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    model__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    model__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    production_line: Mapped[str | None] = mapped_column(Text, nullable=True)
    production_line__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    production_line__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    location: Mapped[str | None] = mapped_column(Text, nullable=True)
    location__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    location__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    criticality: Mapped[str | None] = mapped_column(Text, nullable=True)
    criticality__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    criticality__semantic: Mapped[str] = mapped_column(Text, nullable=False)


# --------------------------------------------------------------------------- #
# bronze.maintenance : 9 colonnes source
# --------------------------------------------------------------------------- #
class Maintenance(TechnicalColumnsMixin, Base):
    __tablename__ = "maintenance"
    __table_args__ = {"schema": BRONZE_SCHEMA}

    maintenance_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    maintenance_id__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    maintenance_id__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    machine_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    machine_code__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    machine_code__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    maintenance_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    maintenance_at__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    maintenance_at__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    maintenance_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    maintenance_type__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    maintenance_type__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    action_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_type__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    action_type__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    component: Mapped[str | None] = mapped_column(Text, nullable=True)
    component__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    component__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    description__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    description__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    related_incident_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    related_incident_id__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    related_incident_id__semantic: Mapped[str] = mapped_column(Text, nullable=False)

    duration_hours: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_hours__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    duration_hours__semantic: Mapped[str] = mapped_column(Text, nullable=False)
