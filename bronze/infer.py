"""Proposition d'une paire (type_orthogonal, type_semantic) par colonne source.

Les valeurs reçues ne sont jamais converties ni modifiées : on les lit
seulement pour tester des formats (regex).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

RULES_VERSION = "infer-v2"  # v2 : ajout des décisions humaines (DECISIONS)

ORTHOGONAL = {"int", "float", "bool", "text"}
SEMANTIC = {"IDENTIFIER", "NUMBER", "DATETIME", "CATEGORIAL", "FREE_TEXT", "UNKNOWN"}

MAX_DISTINCT_CATEGORIAL = 12  # règle 6 et règle 9
MAX_LONGUEUR_COURTE = 30  # "texte court" pour la règle 6
MIN_ECHANTILLON = 30  # règle 9 : en dessous, échantillon trop petit
MAX_CONTRADICTIONS = 5

RE_INT = re.compile(r"^-?\d+$")
RE_FLOAT = re.compile(r"^-?\d+(\.\d+)?$")
RE_DATETIME = re.compile(
    r"^(?:"
    r"\d{4}-\d{2}-\d{2}"  # AAAA-MM-JJ
    r"|\d{2}:\d{2}"  # HH:MM
    r"|\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\+\d{2})?"  # date-heure, fuseau +00 optionnel
    r")$"
)


@dataclass
class ColumnType:
    name: str
    orthogonal: str
    semantic: str
    rule: str
    n_total: int
    n_empty: int
    n_non_empty: int
    n_compatible: int
    contradictions: list[str] = field(default_factory=list)
    needs_review: bool = False
    review_reason: str = ""


def _est_vide(valeur: str | None) -> bool:
    """Règle 1 : seuls "" et None sont vides ("NA", "0", "NULL" ne le sont pas)."""
    return valeur is None or valeur == ""


def _est_identifiant(nom: str) -> bool:
    """Règle 2 : nom = "id", ou finit par "_id" / "_code"."""
    nom = nom.lower()
    return nom == "id" or nom.endswith("_id") or nom.endswith("_code")


def _premiers_distincts(valeurs: Iterable[str], maximum: int) -> list[str]:
    """Jusqu'à `maximum` valeurs distinctes, dans l'ordre d'apparition."""
    vus: list[str] = []
    for v in valeurs:
        if v not in vus:
            vus.append(v)
            if len(vus) == maximum:
                break
    return vus


def infer_column(name: str, values: Iterable[str | None]) -> ColumnType:
    """Propose UNE paire (orthogonal, semantic) pour toute la colonne."""
    valeurs = list(values)  # copie de lecture ; les valeurs ne sont pas modifiées
    non_vides = [v for v in valeurs if not _est_vide(v)]
    n_total = len(valeurs)
    n_non_empty = len(non_vides)
    n_empty = n_total - n_non_empty

    def resultat(orthogonal: str, semantic: str, rule: str, n_compatible: int,
                 contradictions: list[str] | None = None) -> ColumnType:
        return ColumnType(
            name=name, orthogonal=orthogonal, semantic=semantic, rule=rule,
            n_total=n_total, n_empty=n_empty, n_non_empty=n_non_empty,
            n_compatible=n_compatible, contradictions=contradictions or [],
        )

    distincts = set(non_vides)

    # --- Choix de la proposition (règles 2 à 8, dans l'ordre) ---
    if _est_identifiant(name):
        ct = resultat("text", "IDENTIFIER",
                      "R2 : nom 'id' ou finissant par '_id'/'_code' -> identifiant",
                      n_non_empty)
    elif n_non_empty == 0:
        ct = resultat("text", "UNKNOWN", "R8 : aucune valeur non vide", 0)
    else:
        n_date = sum(1 for v in non_vides if RE_DATETIME.match(v))
        n_int = sum(1 for v in non_vides if RE_INT.match(v))
        n_float = sum(1 for v in non_vides if RE_FLOAT.match(v))

        if n_date == n_non_empty:
            ct = resultat("text", "DATETIME",
                          "R3 : 100 % des valeurs au format date / heure / date-heure",
                          n_date)
        elif n_int == n_non_empty:
            ct = resultat("int", "NUMBER", r"R4 : 100 % des valeurs ^-?\d+$", n_int)
        elif n_float == n_non_empty:
            ct = resultat("float", "NUMBER", r"R5 : 100 % des valeurs ^-?\d+(\.\d+)?$",
                          n_float)
        elif n_date == 0 and n_float == 0:
            # Aucune valeur typée : c'est du texte pur.
            if (len(distincts) <= MAX_DISTINCT_CATEGORIAL
                    and max(len(v) for v in distincts) <= MAX_LONGUEUR_COURTE):
                ct = resultat("text", "CATEGORIAL",
                              f"R6 : <= {MAX_DISTINCT_CATEGORIAL} valeurs distinctes "
                              f"et <= {MAX_LONGUEUR_COURTE} caractères",
                              n_non_empty)
            else:
                ct = resultat("text", "FREE_TEXT", "R7 : texte libre", n_non_empty)
        else:
            # R8 : mélange de valeurs typées et non typées. On ne laisse
            # pas la majorité gagner : on montre la partie minoritaire.
            if n_date >= n_float:
                motif, famille, n_type = RE_DATETIME, "date/heure", n_date
            else:
                motif, famille, n_type = RE_FLOAT, "nombre", n_float
            n_autres = n_non_empty - n_type
            if n_type >= n_autres:
                contra = [v for v in non_vides if not motif.match(v)]
                compat = n_type
                detail = f"majorité {famille}, {n_autres} valeur(s) non conformes"
            else:
                contra = [v for v in non_vides if motif.match(v)]
                compat = n_autres
                detail = f"majorité texte, {n_type} valeur(s) au format {famille}"
            ct = resultat("text", "UNKNOWN",
                          f"R8 : aucune règle ne couvre 100 % des valeurs ({detail})",
                          compat, _premiers_distincts(contra, MAX_CONTRADICTIONS))

    # --- Doutes à signaler (règles 6, 8 et 9) ---
    raisons: list[str] = []
    if ct.semantic == "CATEGORIAL":
        raisons.append("sens de la catégorie à confirmer par un humain")
    if ct.semantic == "UNKNOWN":
        raisons.append("aucune règle ne couvre toutes les valeurs")
    if ct.orthogonal == "int":
        if distincts <= {"0", "1"}:
            raisons.append("int avec seulement 0/1 : bool possible")
        elif len(distincts) <= MAX_DISTINCT_CATEGORIAL:
            raisons.append(
                f"int avec {len(distincts)} valeurs distinctes : CATEGORIAL possible"
            )
    if n_non_empty < MIN_ECHANTILLON:
        raisons.append(f"échantillon trop petit ({n_non_empty} < {MIN_ECHANTILLON})")

    ct.needs_review = bool(raisons)
    ct.review_reason = " ; ".join(raisons)

    assert ct.orthogonal in ORTHOGONAL and ct.semantic in SEMANTIC
    return ct


# --------------------------------------------------------------------------- #
# Décisions humaines : elles passent avant les règles automatiques.
# Clé = (table Bronze, colonne) ; valeur = (orthogonal, semantic, justification).
# --------------------------------------------------------------------------- #
_COLONNES_TYPE_INCIDENT = [
    "type_surchauffe", "type_baisse_pression", "type_vibration",
    "type_bruit_mecanique", "type_surconsommation", "type_blocage_mecanique",
    "type_alarme_capteur", "type_arret_urgence", "type_defaut_qualite",
]

DECISIONS: dict[tuple[str, str], tuple[str, str, str]] = {
    ("releves_incidents", "severity"): (
        "int", "NUMBER",
        "validé humain : niveau de gravité 2 à 5 conservé comme nombre"),
    ("releves_incidents", "operator_badge"): (
        "text", "IDENTIFIER",
        "décision humaine : un badge désigne une personne, pas une catégorie"),
    ("releves_incidents", "operator_name"): (
        "text", "IDENTIFIER",
        "décision humaine : un nom désigne une personne ; donnée personnelle (RGPD)"),
    **{
        ("releves_incidents", col): (
            "bool", "CATEGORIAL", "décision humaine : 0/1 = drapeau non/oui")
        for col in _COLONNES_TYPE_INCIDENT
    },
}

BOOL_VALUES = {"0", "1", "true", "false"}


def _est_compatible(orthogonal: str, semantic: str, valeur: str) -> bool:
    """La valeur (non vide) respecte-t-elle le type décidé ? Lecture seule."""
    if orthogonal == "bool":
        return valeur in BOOL_VALUES
    if orthogonal == "int":
        return bool(RE_INT.match(valeur))
    if orthogonal == "float":
        return bool(RE_FLOAT.match(valeur))
    if semantic == "DATETIME":
        return bool(RE_DATETIME.match(valeur))
    return True  # text : tout texte est compatible


def decide_column(table: str, name: str, values: Iterable[str | None]) -> ColumnType:
    """Type final d'une colonne : décision humaine si elle existe, sinon règle automatique."""
    valeurs = list(values)
    ct = infer_column(name, valeurs)  # garde n_total, n_empty, n_non_empty
    decision = DECISIONS.get((table, name))
    if decision is None:
        return ct

    orthogonal, semantic, justification = decision
    assert orthogonal in ORTHOGONAL and semantic in SEMANTIC
    non_vides = [v for v in valeurs if not _est_vide(v)]
    incompatibles = [v for v in non_vides if not _est_compatible(orthogonal, semantic, v)]

    ct.orthogonal = orthogonal
    ct.semantic = semantic
    ct.rule = "DÉCISION HUMAINE : " + justification
    ct.n_compatible = len(non_vides) - len(incompatibles)
    ct.contradictions = _premiers_distincts(incompatibles, MAX_CONTRADICTIONS)
    # Une décision humaine ne doit jamais cacher une contradiction.
    ct.needs_review = bool(incompatibles)
    ct.review_reason = (
        f"{len(incompatibles)} valeur(s) incompatible(s) avec la décision {orthogonal}/{semantic}"
        if incompatibles else ""
    )
    return ct


CHECKSUM_VERSION = "json-values-v1"


def checksum_row(values: list[str | None]) -> str:
    """Empreinte SHA-256 (64 caractères hexa) des valeurs source d'une ligne.

    Seules les valeurs source, dans l'ordre des colonnes : jamais batch_id,
    source_record_index ni les colonnes de type. JSON distingue None (null),
    "" et "NULL", et garde "001" différent de "1". La liste n'est pas modifiée.
    """
    texte = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def completeness(values: list[str | None]) -> Decimal:
    """Part des valeurs non vides, arrondie à 5 décimales (NUMERIC(6,5)).

    Vide = "" ou None uniquement (règle 1). Lève ValueError si la liste est vide.
    """
    if not values:
        raise ValueError("completeness : liste vide")
    presentes = sum(1 for v in values if not _est_vide(v))
    return (Decimal(presentes) / Decimal(len(values))).quantize(
        Decimal("0.00001"), rounding=ROUND_HALF_UP
    )


def _selftest() -> None:
    c = infer_column("machine_id", ["MACH-01", "MACH-02"])
    assert (c.orthogonal, c.semantic) == ("text", "IDENTIFIER"), c

    c = infer_column("timestamp", ["2025-06-01 00:00:00"])
    assert (c.orthogonal, c.semantic) == ("text", "DATETIME"), c

    c = infer_column("temperature_c", ["46.348", "", "48.1"])
    assert (c.orthogonal, c.semantic) == ("float", "NUMBER"), c
    assert (c.n_empty, c.n_non_empty) == (1, 2), c

    c = infer_column("pieces_produced", ["4", "0", "114"])
    assert (c.orthogonal, c.semantic) == ("int", "NUMBER"), c

    c = infer_column("maintenance_id", ["1", "2", "3"])
    assert (c.orthogonal, c.semantic) == ("text", "IDENTIFIER"), c

    c = infer_column("x", ["1", "2", "abc"])
    assert (c.orthogonal, c.semantic) == ("text", "UNKNOWN"), c
    assert c.needs_review and c.contradictions == ["abc"], c

    # Décisions humaines
    c = decide_column("releves_incidents", "type_vibration", ["0", "1", "0"])
    assert (c.orthogonal, c.semantic, c.needs_review) == ("bool", "CATEGORIAL", False), c
    assert c.rule.startswith("DÉCISION HUMAINE"), c

    c = decide_column("releves_incidents", "type_vibration", ["0", "2"])
    assert c.needs_review and c.contradictions == ["2"], c  # 2 n'est pas un booléen

    c = decide_column("releves_incidents", "operator_badge", ["B-01", "B-02"])
    assert (c.orthogonal, c.semantic) == ("text", "IDENTIFIER"), c

    c = decide_column("telemetry", "temperature_c", ["46.3", ""])
    assert (c.orthogonal, c.semantic) == ("float", "NUMBER"), c  # pas de décision
    assert not c.rule.startswith("DÉCISION HUMAINE"), c

    # Empreinte et complétude
    assert checksum_row(["a", "b"]) == checksum_row(["a", "b"])
    assert checksum_row(["001"]) != checksum_row(["1"])
    assert checksum_row([None]) != checksum_row([""])
    assert checksum_row([None]) != checksum_row(["NULL"])
    assert len(checksum_row(["x"])) == 64
    assert completeness(["a", "", "c", None]) == Decimal("0.50000")
    assert completeness(["NA", "0", "NULL"]) == Decimal("1.00000")
    ligne = ["MACH-01", "2025-06-01 00:00:00", "", "198.203", "227.568", "1541.787", "4"]
    assert completeness(ligne) == Decimal("0.85714")  # 6/7

    print(f"{RULES_VERSION} : selftest OK")


if __name__ == "__main__":
    _selftest()
