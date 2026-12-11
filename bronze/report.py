"""Rapport Markdown d'un lot Bronze : artifacts/bronze/rapport_<batch_id>.md

Lancement :
    python -m bronze.report                  # dernier lot chargé
    python -m bronze.report --batch-id UUID  # un lot précis

Le rapport est une LECTURE DU LOT RÉELLEMENT CHARGÉ dans PostgreSQL (comptes
filtrés par batch_id), complétée par le résumé enregistré dans
bronze.ingestion_batch.sources_summary. Rien n'est écrit en base.

Règles : statistiques (min / max / moyenne / médiane) uniquement pour les
colonnes NUMBER, calculées sur les valeurs présentes convertibles (n affiché,
conversions impossibles comptées) ; bornes chronologiques pour DATETIME si le
format est homogène ; aucune statistique pour un identifiant, une catégorie ou
un texte. Aucune valeur des colonnes personnelles n'est affichée.
"""

from __future__ import annotations

import argparse
import json
import re
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, text

from bronze.infer import DECISIONS
from bronze.ingest import RACINE, STRUCTURES, _colonnes_source, _database_url

DOSSIER = RACINE / "artifacts" / "bronze"
COLONNES_PERSONNELLES = {"operator_name", "operator_badge", "comment"}
# Clé « naturelle » attendue unique, pour repérer des quasi-doublons (lecture seule).
CLES_METIER = {"telemetry": ["machine_id", "timestamp"]}
RE_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2}( \d{2}:\d{2}:\d{2}(\+\d{2})?)?|\d{2}:\d{2})$")


# --------------------------------------------------------------------------- #
# Mise en forme (nombres à la française)
# --------------------------------------------------------------------------- #
def _entier(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def _decimal(x: float) -> str:
    """3 décimales à la française ; un nombre entier s'affiche sans décimales."""
    if float(x).is_integer():
        return _entier(int(x))
    return f"{x:,.3f}".replace(",", " ").replace(".", ",")


def _ascii_pur(path: Path) -> bool:
    try:
        path.read_bytes().decode("ascii")
        return True
    except UnicodeDecodeError:
        return False


# --------------------------------------------------------------------------- #
# Lecture du lot
# --------------------------------------------------------------------------- #
def _dernier_lot(conn) -> uuid.UUID:
    bid = conn.execute(text(
        "select batch_id from bronze.ingestion_batch order by datetime desc limit 1"
    )).scalar_one_or_none()
    if bid is None:
        raise RuntimeError("aucun lot dans bronze.ingestion_batch")
    return bid


def _types_postgres(conn, table: str) -> dict[str, str]:
    lignes = conn.execute(text(
        "select column_name, data_type from information_schema.columns "
        "where table_schema = 'bronze' and table_name = :t"
    ), {"t": table}).all()
    return {nom: typ.upper() for nom, typ in lignes}


def _section_table(conn, batch_id: uuid.UUID, s, resume_source: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Renvoie (lignes Markdown de la section, ambiguïtés relevées)."""
    colonnes = _colonnes_source(s.modele)
    df = pd.read_sql(
        text(f"select * from bronze.{s.table} where batch_id = :b"), conn, params={"b": batch_id}
    )
    types_pg = _types_postgres(conn, s.table)
    chemin = RACINE / s.source
    n_pg = len(df)
    lues, inserees, erreurs = (resume_source.get(k) for k in ("lues", "inserees", "erreurs"))
    ambiguites: list[str] = []

    md = [f"## bronze.{s.table}", ""]
    encodage = "US-ASCII (compatible UTF-8), lu en UTF-8" if _ascii_pur(chemin) else "UTF-8"
    md += [
        f"- Source : `{s.source}`" + (f" (INSERT INTO {s.table_sql})" if s.table_sql else ""),
        f"- Taille : {_entier(chemin.stat().st_size)} octets ; encodage : {encodage}",
        f"- SHA-256 du fichier : `{resume_source.get('sha256_fichier', '?')}`",
        f"- Début / fin : {resume_source.get('debut', '?')} → {resume_source.get('fin', '?')}",
        f"- Durée de traitement de la source : {resume_source.get('duree_s', '?')} s",
        f"- Lignes lues : {_entier(lues)} ; insérées : {_entier(inserees)} ; erreurs : {_entier(erreurs)}",
        f"- Champs source : {len(colonnes)} (+ 2 colonnes de type par champ + 4 colonnes techniques)",
    ]
    controle_1 = lues == inserees + erreurs
    controle_2 = n_pg == inserees
    md += [
        f"- Contrôle `lues = insérées + erreurs` : {'✅' if controle_1 else '❌'} "
        f"({_entier(lues)} = {_entier(inserees)} + {_entier(erreurs)})",
        f"- Contrôle PostgreSQL (lignes avec ce batch_id) : {_entier(n_pg)} "
        f"{'✅ = insérées' if controle_2 else '❌ ≠ insérées'}",
        "",
    ]

    # Dictionnaire des colonnes
    md += [
        "| Colonne | SQL | Orthogonal | Sémantique | Origine | Non vides | Vides "
        "| n num. | Non convertibles | Min | Max | Moyenne | Médiane |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    bornes_dates: list[str] = []
    for col in colonnes:
        serie = df[col]
        vides = int((serie.isna() | (serie == "")).sum())
        presentes = serie[~(serie.isna() | (serie == ""))]
        ortho = "/".join(sorted(df[f"{col}__orthogonal"].unique())) if n_pg else "—"
        sem = "/".join(sorted(df[f"{col}__semantic"].unique())) if n_pg else "—"
        origine = "humaine" if (s.table, col) in DECISIONS else "automatique"
        stats = ["—"] * 6
        if sem == "NUMBER" and len(presentes):
            nombres = pd.to_numeric(presentes, errors="coerce")
            ok = nombres.dropna()
            stats = [
                _entier(len(ok)), _entier(int(nombres.isna().sum())),
                *([_decimal(ok.min()), _decimal(ok.max()), _decimal(ok.mean()), _decimal(ok.median())]
                  if len(ok) else ["—"] * 4),
            ]
        elif sem == "DATETIME" and len(presentes):
            if presentes.map(lambda v: bool(RE_ISO.match(v))).all():
                bornes_dates.append(f"- `{col}` : {presentes.min()} → {presentes.max()} "
                                    "(ordre chronologique des textes ISO ; fuseau non indiqué "
                                    "dans la source sauf mention `+00`)")
            else:
                bornes_dates.append(f"- `{col}` : formats hétérogènes, bornes non calculées")
        md.append(
            f"| {col} | {types_pg.get(col, '?')} | {ortho} | {sem} | {origine} | "
            f"{_entier(len(presentes))} | {_entier(vides)} | " + " | ".join(stats) + " |"
        )
        if col in resume_source.get("a_revoir", []):
            ambiguites.append(f"`{s.table}.{col}` : type proposé {ortho}/{sem} non encore validé "
                              "dans DECISIONS (à confirmer par un humain)")
    md.append("")
    if bornes_dates:
        md += ["Bornes des dates / heures :", "", *bornes_dates, ""]

    # Complétude
    if n_pg:
        repartition = df["completeness_ratio"].astype(float).value_counts().sort_index(ascending=False)
        n = len(colonnes)
        morceaux = [f"{_entier(int(v))} ligne(s) à {round(r * n)}/{n}" for r, v in repartition.items()]
        incompletes = int((df["completeness_ratio"].astype(float) < 1).sum())
        md += [f"Complétude : {' ; '.join(morceaux)}.",
               f"Lignes comportant au moins un champ vide : {_entier(incompletes)}.", ""]

        # Doublons (signalés, jamais supprimés)
        copies = int(df["row_checksum"].duplicated().sum())
        md.append(f"Empreintes identiques (copies potentielles exactes) : {_entier(copies)}.")
        if s.table in CLES_METIER:
            cle = CLES_METIER[s.table]
            quasi = df[df.duplicated(cle, keep=False)]
            n_cles = quasi.groupby(cle).ngroups if len(quasi) else 0
            md.append(f"Quasi-doublons sur ({', '.join(cle)}) : {_entier(n_cles)} clé(s) en double, "
                      f"{_entier(len(quasi))} lignes concernées (valeurs différentes, même clé).")
            if n_cles:
                ambiguites.append(f"`{s.table}` : {_entier(n_cles)} couples ({', '.join(cle)}) "
                                  "en double avec des mesures différentes — arbitrage en Silver")
        md.append("")

    if set(colonnes) & COLONNES_PERSONNELLES:
        md += ["Données personnelles : "
               + ", ".join(f"`{c}`" for c in colonnes if c in COLONNES_PERSONNELLES)
               + " — aucun exemple affiché (RGPD) ; à pseudonymiser en Silver.", ""]
    return md, ambiguites


# --------------------------------------------------------------------------- #
# Rapport
# --------------------------------------------------------------------------- #
def generer_rapport(batch_id: str | uuid.UUID | None = None) -> Path:
    engine = create_engine(_database_url())
    try:
        with engine.connect() as conn:
            bid = uuid.UUID(str(batch_id)) if batch_id else _dernier_lot(conn)
            lot = conn.execute(text(
                "select datetime, ended_at, total_duration, status, sources_summary "
                "from bronze.ingestion_batch where batch_id = :b"
            ), {"b": bid}).one()
            resume = json.loads(lot.sources_summary or "{}")
            par_table = {st["table"]: st for st in resume.get("structures", [])}

            md = [
                f"# Rapport d'ingestion Bronze — lot `{bid}`",
                "",
                f"- Statut : **{lot.status}**",
                f"- Début / fin (UTC) : {lot.datetime.isoformat()} → "
                f"{lot.ended_at.isoformat() if lot.ended_at else '—'}",
                f"- Durée totale du lot : {lot.total_duration} s",
                f"- Règles de typage : `{resume.get('rules_version', '?')}` ; "
                f"checksum : SHA-256 / `{resume.get('checksum_version', '?')}`",
                f"- Fichier d'erreurs : {resume.get('fichier_erreurs') or 'aucun (0 erreur)'}",
                f"- Manifest du lot : {resume.get('fichier_manifest') or 'aucun (lot antérieur au manifest)'}",
                "",
                "## Règles appliquées",
                "",
                "- Valeurs source stockées en `TEXT`, **sans conversion** ; `\"\"` reste `\"\"`, "
                "`NULL` SQL reste `NULL` (distinct de la chaîne `\"NULL\"`).",
                "- CSV lus avec `csv` (UTF-8, `newline=\"\"`) ; SQL lu avec `sqlglot` "
                "(seuls les `INSERT ... VALUES` littéraux ; le SQL source n'est jamais exécuté).",
                "- `source_record_index` : rang dans la source logique, à partir de 1, en-tête non compté.",
                "- Checksum : SHA-256 du tableau JSON ordonné des seules valeurs source "
                "(`separators=(\",\", \":\")`, `ensure_ascii=False`) ; hors batch_id et types.",
                "- Complétude : champs non vides / champs source ; vide = `\"\"` ou `NULL` uniquement "
                "(`\"NA\"`, `\"0\"`, `\"NULL\"` comptent comme présents). Ce n'est pas un indice de fiabilité.",
                "- Types : une paire (orthogonal, sémantique) par colonne = **hypothèse**, pas un fait métier ; "
                "les décisions humaines sont marquées « humaine ».",
                "- Statistiques : seulement pour les colonnes NUMBER, sur les valeurs présentes convertibles "
                "(lecture seule, rien n'est converti en base).",
                "",
            ]
            ambiguites: list[str] = []
            for s in STRUCTURES:
                section, amb = _section_table(conn, bid, s, par_table.get(f"bronze.{s.table}", {}))
                md += section
                ambiguites += amb

            md += ["## Décisions humaines (DECISIONS)", ""]
            md += [f"- `{t}.{c}` → {o} / {sm} : {j}" for (t, c), (o, sm, j) in DECISIONS.items()]
            md += ["", "## Ambiguïtés et points pour Silver", ""]
            md += [f"- {a}" for a in ambiguites] or ["- aucune"]
            md.append("")
    finally:
        engine.dispose()

    DOSSIER.mkdir(parents=True, exist_ok=True)
    chemin = DOSSIER / f"rapport_{bid}.md"
    chemin.write_text("\n".join(md), encoding="utf-8")
    return chemin


def main() -> None:
    parser = argparse.ArgumentParser(description="Rapport Markdown d'un lot Bronze")
    parser.add_argument("--batch-id", help="UUID du lot (par défaut : le dernier)")
    args = parser.parse_args()
    chemin = generer_rapport(args.batch_id)
    print(f"rapport écrit : {chemin.relative_to(RACINE)}")


if __name__ == "__main__":
    main()
