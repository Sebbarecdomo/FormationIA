"""Ingestion Bronze : charge les 4 sources dans le schéma PostgreSQL `bronze`.

Lancement :
    python -m bronze.ingest            # vrai chargement (nouveau lot)
    python -m bronze.ingest --check    # à blanc : aucune écriture en base

Le notebook appelle la même fonction : run_ingestion(check=...).

Frontières de transaction
-------------------------
1. Le lot (bronze.ingestion_batch, statut RUNNING) est créé et validé (commit)
   AVANT toute ligne : les lignes y font référence (clé étrangère), et un
   chargement qui plante reste visible dans le registre.
2. Les lignes sont insérées par paquets de 1 000 : 1 paquet = 1 transaction.
   Un paquet validé reste en base même si la suite échoue.
3. Si un paquet échoue, il est annulé (rollback) puis rejoué ligne par ligne,
   chaque ligne dans un savepoint (session.begin_nested()) : les lignes
   correctes passent, les fautives sont notées dans le fichier d'erreurs.
4. À la fin (même après une erreur fatale), le lot est mis à jour : statut,
   fin, durée, résumé par source.
5. Puis le manifest artifacts/bronze/manifest_<batch_id>.json est écrit : la
   fiche d'identité du lot (fichiers d'entrée et leurs empreintes, tables,
   compteurs, versions des règles), lisible sans accès à PostgreSQL.
   Mode --check : ni lot, ni journal d'erreurs, ni manifest.

Règles : valeurs source jamais converties ; aucune suppression ni
déduplication ; une nouvelle exécution = un nouveau batch_id.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from bronze.infer import (
    CHECKSUM_VERSION,
    RULES_VERSION,
    checksum_row,
    completeness,
    decide_column,
)
from bronze.models import Base, IngestionBatch, Machine, Maintenance, ReleveIncident, Telemetry
from bronze.sources import iter_csv_records, lire_insert_values

RACINE = Path(__file__).resolve().parent.parent  # dossier du projet
DOSSIER_ERREURS = RACINE / "artifacts" / "bronze"
TAILLE_PAQUET = 1000
MANIFEST_VERSION = "bronze-manifest-v1"
COLONNES_TECHNIQUES = {"batch_id", "source_record_index", "row_checksum", "completeness_ratio"}


@dataclass(frozen=True)
class Structure:
    table: str  # nom de la table Bronze (sans le schéma)
    source: str  # chemin relatif à la racine du projet
    modele: type[Base]
    table_sql: str | None = None  # pour un fichier .sql : la table logique de l'INSERT


STRUCTURES = [
    Structure("telemetry", "datas/telemetry.csv", Telemetry),
    Structure("releves_incidents", "datas/releves_incidents.csv", ReleveIncident),
    Structure("machine", "datas/machine.sql", Machine, table_sql="machine"),
    Structure("maintenance", "datas/machine.sql", Maintenance, table_sql="maintenance"),
]


# --------------------------------------------------------------------------- #
# Outils
# --------------------------------------------------------------------------- #
def _database_url() -> str:
    """DATABASE_URL depuis l'environnement, sinon depuis le fichier .env du projet."""
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    fichier = RACINE / ".env"
    if fichier.exists():
        for ligne in fichier.read_text(encoding="utf-8").splitlines():
            ligne = ligne.strip()
            if not ligne or ligne.startswith("#") or "=" not in ligne:
                continue
            cle, valeur = ligne.split("=", 1)
            if cle.strip() == "DATABASE_URL":
                return valeur.strip().strip('"').strip("'")
    raise RuntimeError("DATABASE_URL introuvable (ni dans l'environnement, ni dans .env)")


def _colonnes_source(modele: type[Base]) -> list[str]:
    """Colonnes source du modèle, dans l'ordre déclaré (sans technique ni types)."""
    return [
        c.name
        for c in modele.__table__.columns
        if c.name not in COLONNES_TECHNIQUES
        and not c.name.endswith(("__orthogonal", "__semantic"))
    ]


def _sha256_fichier(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def _maintenant() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


# --------------------------------------------------------------------------- #
# Manifest du lot
# --------------------------------------------------------------------------- #
def _chemin_manifest(batch_id: str, dossier: Path = DOSSIER_ERREURS) -> Path:
    return dossier / f"manifest_{batch_id}.json"


def construire_manifest(resume: dict[str, Any]) -> dict[str, Any]:
    """Fiche d'identité du lot, construite à partir du résumé (rien n'est recalculé).

    Uniquement des chemins relatifs, des tailles, des empreintes et des compteurs :
    ni secret, ni URL de base, ni valeur source.
    """
    fichiers: dict[str, dict[str, Any]] = {}
    for st in resume.get("structures", []):
        f = fichiers.setdefault(st["source"], {
            "chemin": st["source"],
            "taille_octets": st["taille_octets"],
            "encodage": st["encodage"],
            "sha256": st["sha256_fichier"],
            "tables_produites": [],
        })
        f["tables_produites"].append(st["table"])  # machine.sql -> 2 tables

    batch_id = resume["batch_id"]
    return {
        "manifest_version": MANIFEST_VERSION,
        "batch_id": batch_id,
        "mode": resume.get("mode"),
        "statut": resume.get("statut"),
        "debut_utc": resume.get("debut"),
        "fin_utc": resume.get("fin"),
        "duree_s": resume.get("duree_s"),
        "rules_version": resume.get("rules_version"),
        "checksum_version": resume.get("checksum_version"),
        "fichiers_source": list(fichiers.values()),
        "tables": [
            {
                "table": st["table"],
                "source": st["source"],
                "colonnes_source": st["colonnes_source"],
                "lues": st["lues"],
                "inserees": st["inserees"],
                "erreurs": st["erreurs"],
                "controle_lues_egal_inserees_plus_erreurs":
                    st["lues"] == st["inserees"] + st["erreurs"],
                "debut_utc": st["debut"],
                "fin_utc": st["fin"],
                "duree_s": st["duree_s"],
            }
            for st in resume.get("structures", [])
        ],
        "totaux": {
            "lues": sum(st["lues"] for st in resume.get("structures", [])),
            "inserees": sum(st["inserees"] for st in resume.get("structures", [])),
            "erreurs": sum(st["erreurs"] for st in resume.get("structures", [])),
        },
        "erreur_fatale": resume.get("erreur_fatale"),
        "artefacts": {
            "journal_erreurs": resume.get("fichier_erreurs"),
            "rapport": f"artifacts/bronze/rapport_{batch_id}.md (créé par make report)",
        },
    }


def ecrire_manifest(resume: dict[str, Any], dossier: Path = DOSSIER_ERREURS) -> Path:
    """Écrit le manifest en JSON UTF-8 : d'abord un fichier temporaire, puis
    renommage, pour ne jamais laisser un manifest à moitié écrit."""
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = _chemin_manifest(resume["batch_id"], dossier)
    temporaire = chemin.with_suffix(".json.tmp")
    temporaire.write_text(
        json.dumps(construire_manifest(resume), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporaire, chemin)
    return chemin


def _lire_structure(
    s: Structure, cache_sql: dict[str, Any]
) -> tuple[list[str], list[tuple[int, list[str | None] | None, str | None]]]:
    """Renvoie (colonnes lues, [(source_record_index, valeurs ou None, erreur ou None)])."""
    chemin = RACINE / s.source
    if s.table_sql is None:
        entete, enregistrements = iter_csv_records(chemin)
        return entete, list(enregistrements)
    if s.source not in cache_sql:  # machine.sql n'est lu qu'une fois
        cache_sql[s.source] = lire_insert_values(chemin)
    tables = cache_sql[s.source]
    if s.table_sql not in tables:
        raise ValueError(f"{s.source} : aucun INSERT INTO {s.table_sql}")
    colonnes, lignes = tables[s.table_sql]
    return colonnes, [(i, valeurs, None) for i, valeurs in enumerate(lignes, start=1)]


class JournalErreurs:
    """Une ligne JSON par erreur, sans aucune valeur de ligne (données personnelles)."""

    def __init__(self, batch_id: uuid.UUID, actif: bool) -> None:
        self.batch_id = batch_id
        self.actif = actif
        self.chemin = DOSSIER_ERREURS / f"errors_{batch_id}.jsonl"

    def noter(self, s: Structure, index: int, categorie: str) -> None:
        if not self.actif:
            return
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        with self.chemin.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "batch_id": str(self.batch_id),
                "source": s.source,
                "table": f"bronze.{s.table}",
                "source_record_index": index,
                "categorie": categorie,
            }, ensure_ascii=False) + "\n")


def _paquets(elements: list[Any], taille: int) -> Iterator[list[Any]]:
    for debut in range(0, len(elements), taille):
        yield elements[debut:debut + taille]


def _inserer_paquet(
    session: Session, s: Structure, paquet: list[tuple[int, dict[str, Any]]],
    journal: JournalErreurs,
) -> tuple[int, int]:
    """Insère un paquet ; en cas d'échec, rejoue ligne par ligne. Renvoie (insérées, erreurs)."""
    try:
        session.add_all([s.modele(**valeurs) for _, valeurs in paquet])
        session.commit()
        return len(paquet), 0
    except SQLAlchemyError:
        session.rollback()  # le paquet entier est annulé

    inserees = erreurs = 0
    for index, valeurs in paquet:
        try:
            with session.begin_nested():  # savepoint : n'annule que cette ligne
                session.add(s.modele(**valeurs))
            inserees += 1
        except SQLAlchemyError as exc:
            erreurs += 1
            journal.noter(s, index, type(exc).__name__)
    session.commit()
    return inserees, erreurs


# --------------------------------------------------------------------------- #
# Ingestion
# --------------------------------------------------------------------------- #
def _traiter_structure(
    s: Structure, batch_id: uuid.UUID, check: bool, session: Session | None,
    journal: JournalErreurs, cache_sql: dict[str, Any],
) -> dict[str, Any]:
    debut, t0 = _maintenant(), time.perf_counter()
    chemin = RACINE / s.source

    colonnes, enregistrements = _lire_structure(s, cache_sql)
    attendues = _colonnes_source(s.modele)
    if colonnes != attendues:
        raise ValueError(
            f"{s.source} -> bronze.{s.table} : colonnes lues {colonnes} "
            f"différentes du modèle {attendues}"
        )

    valides = [(i, v) for i, v, err in enregistrements if err is None]
    erreurs = 0
    for i, _, err in enregistrements:
        if err is not None:
            erreurs += 1
            journal.noter(s, i, err)

    # Types : UNE paire par colonne, calculée sur toutes les valeurs valides.
    types = {
        col: decide_column(s.table, col, [v[k] for _, v in valides])
        for k, col in enumerate(colonnes)
    }

    lignes: list[tuple[int, dict[str, Any]]] = []
    for index, valeurs in valides:
        donnees: dict[str, Any] = {
            "batch_id": batch_id,
            "source_record_index": index,
            "row_checksum": checksum_row(valeurs),
            "completeness_ratio": completeness(valeurs),
        }
        for col, val in zip(colonnes, valeurs, strict=True):
            donnees[col] = val  # valeur d'origine, jamais convertie
            donnees[f"{col}__orthogonal"] = types[col].orthogonal
            donnees[f"{col}__semantic"] = types[col].semantic
        lignes.append((index, donnees))

    inserees = 0
    if not check:
        assert session is not None
        for paquet in _paquets(lignes, TAILLE_PAQUET):
            ok, ko = _inserer_paquet(session, s, paquet, journal)
            inserees += ok
            erreurs += ko

    fin = _maintenant()
    return {
        "table": f"bronze.{s.table}",
        "source": s.source,
        "taille_octets": chemin.stat().st_size,
        "encodage": "utf-8",
        "sha256_fichier": _sha256_fichier(chemin),
        "debut": debut.isoformat(),
        "fin": fin.isoformat(),
        "duree_s": round(time.perf_counter() - t0, 3),
        "lues": len(enregistrements),
        "valides": len(valides),
        "inserees": inserees,
        "erreurs": erreurs,
        "colonnes_source": len(colonnes),
        "a_revoir": [c for c, t in types.items() if t.needs_review],
    }


def run_ingestion(check: bool = False) -> dict[str, Any]:
    """Charge les 4 sources dans un nouveau lot. check=True : aucune écriture en base."""
    batch_id = uuid.uuid4()  # UNE seule fois par exécution
    debut, t0 = _maintenant(), time.perf_counter()
    journal = JournalErreurs(batch_id, actif=not check)
    resume: dict[str, Any] = {
        "batch_id": str(batch_id),
        "mode": "check" if check else "load",
        "rules_version": RULES_VERSION,
        "checksum_version": CHECKSUM_VERSION,
        "structures": [],
    }

    engine = None
    session: Session | None = None
    if not check:
        engine = create_engine(_database_url())
        with Session(engine) as s0:
            s0.add(IngestionBatch(batch_id=batch_id, datetime=debut, status="RUNNING"))
            s0.commit()
        session = Session(engine, expire_on_commit=False)

    statut = "FAILED"
    erreur_fatale: BaseException | None = None
    try:
        cache_sql: dict[str, Any] = {}
        for s in STRUCTURES:
            resume["structures"].append(
                _traiter_structure(s, batch_id, check, session, journal, cache_sql)
            )

        # Aucune ligne ne doit disparaître en silence.
        for st in resume["structures"]:
            attendu = st["valides"] if check else st["inserees"]
            if st["lues"] != attendu + st["erreurs"]:
                raise RuntimeError(
                    f"{st['table']} : lues={st['lues']} != "
                    f"{'valides' if check else 'insérées'}={attendu} + erreurs={st['erreurs']}"
                )

        total_erreurs = sum(st["erreurs"] for st in resume["structures"])
        total_ok = sum(st["valides" if check else "inserees"] for st in resume["structures"])
        if total_ok == 0:
            statut = "FAILED"
        elif total_erreurs:
            statut = "PARTIAL"
        else:
            statut = "SUCCEEDED"
    except BaseException as exc:
        statut, erreur_fatale = "FAILED", exc
        resume["erreur_fatale"] = f"{type(exc).__name__}: {exc}"
    finally:
        if session is not None:
            session.close()
        resume["statut"] = statut
        resume["debut"] = debut.isoformat()
        resume["fin"] = _maintenant().isoformat()
        resume["duree_s"] = round(time.perf_counter() - t0, 3)
        resume["fichier_erreurs"] = (
            str(journal.chemin.relative_to(RACINE)) if journal.chemin.exists() else None
        )
        if not check:  # chemin connu d'avance : il figure aussi en base
            resume["fichier_manifest"] = (
                _chemin_manifest(resume["batch_id"]).relative_to(RACINE).as_posix()
            )
        if engine is not None:
            with Session(engine) as s1:
                lot = s1.get(IngestionBatch, batch_id)
                lot.status = statut
                lot.ended_at = _maintenant()
                lot.total_duration = Decimal(str(resume["duree_s"]))
                lot.sources_summary = json.dumps(resume, ensure_ascii=False)
                s1.commit()
            engine.dispose()
        if not check:
            ecrire_manifest(resume)  # même contenu que sources_summary, mis en forme

    if erreur_fatale is not None:
        raise erreur_fatale
    return resume


def afficher_resume(resume: dict[str, Any]) -> None:
    print(f"batch_id : {resume['batch_id']}  ({resume['mode']})")
    print(f"statut   : {resume['statut']}   durée : {resume['duree_s']} s")
    print(f"règles   : {resume['rules_version']} / {resume['checksum_version']}")
    col = "valides" if resume["mode"] == "check" else "inserees"
    print(f"\n{'table':28} {'lues':>8} {col:>9} {'erreurs':>8} {'durée s':>8}")
    for st in resume["structures"]:
        print(f"{st['table']:28} {st['lues']:>8} {st[col]:>9} {st['erreurs']:>8} {st['duree_s']:>8}")
    if resume.get("fichier_erreurs"):
        print(f"\nerreurs détaillées : {resume['fichier_erreurs']}")
    if resume.get("fichier_manifest"):
        print(f"manifest : {resume['fichier_manifest']}")
    if resume.get("erreur_fatale"):
        print(f"\nERREUR FATALE : {resume['erreur_fatale']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingestion Bronze")
    parser.add_argument("--check", action="store_true",
                        help="tout vérifier sans rien écrire en base")
    args = parser.parse_args()
    try:
        resume = run_ingestion(check=args.check)
    except Exception as exc:
        print(f"ERREUR FATALE : {type(exc).__name__}: {exc}")
        raise SystemExit(1)
    afficher_resume(resume)
    if resume["statut"] != "SUCCEEDED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
