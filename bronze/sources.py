"""Lecture brute des sources (CSV et fichier SQL d'INSERT).

Aucune conversion de type : tout reste en texte.
- CSV : "" reste "" (jamais None ni NaN).
- SQL : NULL devient None (jamais la chaîne "NULL").
Ce module est réutilisé plus tard par l'ingestion Bronze.
"""

from __future__ import annotations

import csv
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import sqlglot
from sqlglot import exp


def _verifier_entete(entete: list[str], source: str) -> None:
    """Lève ValueError si l'en-tête est vide ou contient des noms en double."""
    if not entete:
        raise ValueError(f"{source} : en-tête vide")
    doublons = [nom for nom, n in Counter(entete).items() if n > 1]
    if doublons:
        raise ValueError(f"{source} : en-têtes dupliqués {doublons}")


def lire_csv(path: Path) -> tuple[list[str], Iterator[list[str]]]:
    """Renvoie (en-tête, itérateur de lignes) d'un fichier CSV UTF-8.

    L'en-tête est lu et vérifié tout de suite. Les lignes sont lues
    à la demande (le fichier n'est pas chargé en mémoire en entier).
    Lève ValueError (avec le numéro de ligne) si une ligne n'a pas
    le même nombre de champs que l'en-tête.
    """
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as f:
        entete = next(csv.reader(f), [])
    _verifier_entete(entete, str(path))

    def lignes() -> Iterator[list[str]]:
        # On rouvre le fichier : le `with` garantit sa fermeture
        # à la fin de la lecture.
        with path.open(newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            next(reader)  # saute l'en-tête, déjà vérifié
            for ligne in reader:
                if len(ligne) != len(entete):
                    raise ValueError(
                        f"{path} ligne {reader.line_num} : {len(ligne)} champs "
                        f"au lieu de {len(entete)}"
                    )
                yield ligne  # "" reste "", aucune conversion

    return entete, lignes()


def iter_csv_records(
    path: Path,
) -> tuple[list[str], Iterator[tuple[int, list[str] | None, str | None]]]:
    """Comme lire_csv, mais une ligne de mauvaise largeur ne bloque pas la lecture.

    Renvoie (en-tête, itérateur de (source_record_index, valeurs, erreur)) :
    - source_record_index commence à 1 pour la 1re ligne de données
      (l'en-tête n'est pas compté) ;
    - ligne correcte  -> (index, valeurs, None)   ("" reste "") ;
    - mauvaise largeur -> (index, None, "csv_width") : l'ingestion la note
      comme erreur et continue.
    Un en-tête vide ou dupliqué reste une erreur fatale (ValueError).
    """
    path = Path(path)
    with path.open(newline="", encoding="utf-8") as f:
        entete = next(csv.reader(f), [])
    _verifier_entete(entete, str(path))

    def enregistrements() -> Iterator[tuple[int, list[str] | None, str | None]]:
        with path.open(newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            next(reader)  # en-tête déjà vérifié
            for index, ligne in enumerate(reader, start=1):
                if len(ligne) != len(entete):
                    yield index, None, "csv_width"
                else:
                    yield index, ligne, None

    return entete, enregistrements()


def _valeur_brute(expression: exp.Expression) -> str | None:
    """Convertit une valeur d'un VALUES en texte brut (ou None pour NULL)."""
    if isinstance(expression, exp.Null):
        return None
    if isinstance(expression, exp.Boolean):
        return "true" if expression.this else "false"
    if isinstance(expression, exp.Literal):
        return str(expression.this)
    raise ValueError(f"valeur non supportée dans VALUES : {expression.sql()}")


def lire_insert_values(
    path: Path,
) -> dict[str, tuple[list[str], list[list[str | None]]]]:
    """Lit les INSERT INTO ... VALUES d'un fichier SQL PostgreSQL, sans rien exécuter.

    Tout ce qui n'est pas un INSERT (BEGIN, CREATE TABLE, CREATE INDEX,
    COMMIT...) est ignoré. Renvoie {nom_table: (colonnes, lignes)}.
    Si une table a plusieurs INSERT, leurs lignes sont mises bout à bout
    (à condition que les colonnes soient identiques).
    """
    path = Path(path)
    texte = path.read_text(encoding="utf-8")
    resultat: dict[str, tuple[list[str], list[list[str | None]]]] = {}

    for instruction in sqlglot.parse(texte, read="postgres"):
        if not isinstance(instruction, exp.Insert):
            continue

        cible = instruction.this
        if not isinstance(cible, exp.Schema) or not cible.expressions:
            raise ValueError(
                f"{path} : INSERT sans liste de colonnes explicite : "
                f"{instruction.sql()[:80]}"
            )
        table = cible.this.name
        colonnes = [col.name for col in cible.expressions]
        _verifier_entete(colonnes, f"{path} table {table}")

        source = instruction.expression
        if not isinstance(source, exp.Values):
            raise ValueError(
                f"{path} table {table} : seul INSERT ... VALUES est accepté "
                f"(reçu {type(source).__name__})"
            )

        lignes: list[list[str | None]] = []
        for numero, tuple_ in enumerate(source.expressions, start=1):
            valeurs = tuple_.expressions
            if len(valeurs) != len(colonnes):
                raise ValueError(
                    f"{path} table {table} tuple {numero} : {len(valeurs)} valeurs "
                    f"au lieu de {len(colonnes)}"
                )
            lignes.append([_valeur_brute(v) for v in valeurs])

        if table in resultat:
            colonnes_avant, lignes_avant = resultat[table]
            if colonnes_avant != colonnes:
                raise ValueError(
                    f"{path} table {table} : deux INSERT avec des colonnes différentes"
                )
            lignes_avant.extend(lignes)
        else:
            resultat[table] = (colonnes, lignes)

    return resultat
