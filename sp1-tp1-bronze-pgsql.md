# Atelier Indusense — construire le Bronze avec PostgreSQL, SQLAlchemy et un LLM

- **Public :** stagiaires ML Engineer
- **Prérequis :** Python 3.13 ou supérieur · `uv` · Docker · le `docker-compose.yml` PostgreSQL + pgAdmin fourni par le formateur
- **Objectif :** produire un Bronze vérifiable, puis disposer d'une base solide pour Silver → Gold

---

## Sommaire

0. [Le résultat attendu, avant de coder](#0-le-résultat-attendu-avant-de-coder)
1. [Démarrer l'environnement](#1-démarrer-lenvironnement)
2. [Inventorier et fixer le contrat de sources](#2-inventorier-et-fixer-le-contrat-de-sources)
3. [Décrire les tables avec SQLAlchemy, puis migrer avec Alembic](#3-décrire-les-tables-avec-sqlalchemy-puis-migrer-avec-alembic)
4. [Ajouter un Makefile lisible](#4-ajouter-un-makefile-lisible)
5. [Construire le notebook en cinq cellules avec le LLM](#5-construire-le-notebook-en-cinq-cellules-avec-le-llm)
6. [Exemple de sortie pour `telemetry.csv`](#6-exemple-de-sortie-pour-telemetrycsv)
7. [Petits contrôles à faire exécuter en classe](#7-petits-contrôles-à-faire-exécuter-en-classe)

---

## 0. Le résultat attendu, avant de coder

**Principe :** une source logique donne une table dans le schéma PostgreSQL `bronze`.

Le dossier de référence de cet atelier est `~/Volumes/bob_works/devspace~/indusense_full/datas`. Dans les commandes ci-dessous, les stagiaires placent une **copie** de ses trois sources dans le `datas/` de leur projet.

### Les sources et leurs tables cibles

| Source                        | Structure lue                    | Table cible                |                Volume |
| ----------------------------- | -------------------------------- | -------------------------- | --------------------: |
| `datas/telemetry.csv`         | relevés de télémétrie (7 champs) | `bronze.telemetry`         |        135 626 lignes |
| `datas/releves_incidents.csv` | relevés d'incidents              | `bronze.releves_incidents` |          1 245 lignes |
| `datas/machine.sql`           | `INSERT INTO machine`            | `bronze.machine`           |    15 enregistrements |
| `datas/machine.sql`           | `INSERT INTO maintenance`        | `bronze.maintenance`       |   115 enregistrements |
| Une exécution de l'ingestion  | informations sur le lot          | `bronze.ingestion_batch`   | 1 ligne par exécution |

Particularités à garder en tête :

- **`bronze.releves_incidents`** : présence de texte libre et de données relatives aux opérateurs.
- **`bronze.maintenance`** : un `NULL` SQL reste distinct de la chaîne `"NULL"`.
- **`bronze.ingestion_batch`** : une ligne par exécution, avec le même `batch_id` que dans les quatre tables.

### Un fichier SQL peut produire plusieurs tables

- Les `CREATE TABLE`, contraintes, index et `ON CONFLICT` du fichier décrivent le **système d'origine** : ils ne deviennent pas automatiquement le schéma Bronze.
- Nous lisons les lignes des `INSERT` et créons **nos propres tables** avec SQLAlchemy et Alembic.
- Si un autre fichier ne contient que du DDL, l'inventaire le signale mais aucune ligne Bronze supplémentaire n'est créée.

> ℹ️ Le projet de référence contient déjà une autre implémentation du Bronze. Cet atelier suit **le contrat demandé ici** : valeurs source en texte et deux colonnes de types inférés par champ.

### Ce qu'une ligne doit conserver

#### Trois colonnes par champ source

Pour chaque champ source `x`, la table contient :

| Colonne         | Type SQL | Contenu                               |
| --------------- | -------- | ------------------------------------- |
| `x`             | `TEXT`   | valeur source, sans conversion métier |
| `x__orthogonal` | `TEXT`   | type orthogonal proposé               |
| `x__semantic`   | `TEXT`   | type sémantique proposé               |

Par exemple :

| Champ source      | Valeur conservée      | Type orthogonal proposé | Type sémantique proposé |
| ----------------- | --------------------- | ----------------------- | ----------------------- |
| `machine_id`      | `MACH-01`             | `text`                  | `IDENTIFIER`            |
| `timestamp`       | `2025-06-01 00:00:00` | `text`                  | `DATETIME`              |
| `temperature_c`   | `46.348`              | `float`                 | `NUMBER`                |
| `pieces_produced` | `4`                   | `int`                   | `NUMBER`                |

Les types sont des **hypothèses documentées**, pas des conversions du champ source :

- `timestamp` reste du texte en Bronze.
- Autres familles possibles : `bool`, `CATEGORIAL`, `FREE_TEXT`, `UNKNOWN`.
- Un identifiant composé uniquement de chiffres peut rester `text` / `IDENTIFIER`.
- Enregistrer une règle, la taille de l'échantillon et les cas ambigus.

> ⚠️ Ne jamais présenter une inférence LLM comme un fait métier établi.

#### Quatre colonnes techniques par ligne

| Colonne               | Type       | Contenu                                                             |
| --------------------- | ---------- | ------------------------------------------------------------------- |
| `batch_id`            | `UUID`     | identifiant du lot (une exécution de l'ingestion)                   |
| `source_record_index` | `INTEGER`  | rang de l'enregistrement dans sa source logique, sans l'en-tête CSV |
| `row_checksum`        | `CHAR(64)` | empreinte SHA-256 des valeurs source                                |
| `completeness_ratio`  | `NUMERIC`  | part des champs source non vides, entre 0 et 1                      |

- Clé primaire recommandée : `(batch_id, source_record_index)` **dans chaque table**.
- Les mêmes valeurs dans deux lots restent deux observations Bronze distinctes.

#### Le checksum (`row_checksum`)

**Définition :** SHA-256 du tableau JSON ordonné des **seules valeurs source**, dans l'ordre des colonnes déclaré.

| À conserver dans le calcul                  | À exclure du calcul          |
| ------------------------------------------- | ---------------------------- |
| les chaînes vides                           | `batch_id`                   |
| les zéros en tête                           | les types inférés            |
| les espaces                                 | les autres champs techniques |
| la distinction `null` SQL / chaîne `"NULL"` |                              |

- Versionner cette convention (`checksum_version = "json-values-v1"`) dans le rapport.
- Une empreinte identique signale une copie potentielle ; elle ne déclenche **aucune suppression** en Bronze.
- Silver recopie l'empreinte et vérifie aussi le contenu.
- La « somme » des valeurs désigne ici leur empreinte, **pas** une addition numérique.

#### La complétude (`completeness_ratio`)

Calculée sur la ligne :

```text
complétude = nombre de champs source non vides / nombre total de champs source
```

Au départ, la règle d'absence est la suivante :

| Valeur lue              | Comptée comme                                |
| ----------------------- | -------------------------------------------- |
| `""` (chaîne vide)      | absente                                      |
| un vrai `None`          | absente                                      |
| `"NA"`, `"0"`, `"NULL"` | présente, jusqu'à une règle métier explicite |

> ℹ️ Ce ratio n'est pas un indice général de fiabilité.

---

## 1. Démarrer l'environnement

Dans la racine du projet des stagiaires, celle qui contient `docker-compose.yml` et `datas/` :

```bash
# Si pyproject.toml n'existe pas encore :
uv init --python 3.15
uv python pin 3.15
uv add sqlalchemy 'psycopg[binary]' alembic pandas sqlglot
uv add --dev ipykernel jupyterlab
# Facultatif, pour contrôler des DataFrames après la lecture :
uv add 'pandera[pandas]'

uv sync
docker compose up -d
docker compose ps
```

### À quoi sert chaque dépendance

| Dépendance        | Utilisation ici                                                                                  |
| ----------------- | ------------------------------------------------------------------------------------------------ |
| `sqlalchemy`      | modèles de tables, sessions et insertion ORM                                                     |
| `psycopg[binary]` | pilote PostgreSQL utilisé par SQLAlchemy, dialecte `postgresql+psycopg`                          |
| `alembic`         | migrations du schéma `bronze`                                                                    |
| `pandas`          | exploration et statistiques du rapport, **sans** laisser `read_csv` convertir les valeurs Bronze |
| `sqlglot`         | lecture structurée des `INSERT ... VALUES` du fichier SQL                                        |
| `pandera`         | optionnel : validations d'un tableau de contrôle ; inutile pour la simple conservation brute     |

> ℹ️ Pourquoi `sqlglot` : `sqlparse` seul ne suffit pas à extraire les tuples des `INSERT`.

### Le fichier `.env`

Le fichier `.env` local, **ignoré par Git**, fournit l'adresse de la base :

```text
DATABASE_URL=postgresql+psycopg://UTILISATEUR:MOT_DE_PASSE@localhost:5432/NOM_BASE
```

Reprendre **les vrais** identifiants et le port publié par le Compose du formateur. Le nom d'hôte dépend de l'endroit où tourne Python :

| Python est lancé…                | Nom d'hôte à utiliser        |
| -------------------------------- | ---------------------------- |
| sur l'hôte                       | `localhost`                  |
| dans un conteneur du même réseau | le nom de service PostgreSQL |

Vérifier la connexion sans afficher le mot de passe :

```bash
uv run --env-file .env python -c "import os; from sqlalchemy import create_engine, text; e=create_engine(os.environ['DATABASE_URL']); print(e.connect().execute(text('select 1')).scalar_one())"
```

> **À faire dire à un stagiaire :** `1` confirme la connexion ; cela ne prouve pas encore que les tables sont correctes. PgAdmin sert à inspecter la base, et non à remplacer les migrations.

---

## 2. Inventorier et fixer le contrat de sources

### À noter pour chaque fichier, avant toute génération de code

- taille en **octets** ;
- encodage détecté ou retenu ;
- délimiteur CSV ;
- en-têtes dans leur ordre ;
- tables et colonnes des `INSERT` SQL ;
- lignes attendues.

### Règles de lecture

| Élément lu           | Règle                                                                                          |
| -------------------- | ---------------------------------------------------------------------------------------------- |
| Fichier CSV          | lire avec `csv.DictReader(..., newline="", encoding="utf-8")` ; ne pas convertir `""` en `NaN` |
| Valeur SQL littérale | décodée, puis convertie en texte si elle est présente                                          |
| `NULL` SQL           | devient `None` et reste SQL `NULL` dans la colonne `TEXT`                                      |

### 💬 Prompt 1 — inventaire, sans écriture en base

> Tu es mon binôme Python 3.13. Examine exclusivement les fichiers `datas/telemetry.csv`, `datas/releves_incidents.csv` et `datas/machine.sql`. Produis une cellule de notebook qui affiche taille en octets, encodage, colonnes, nombres d'enregistrements et table logique de chaque `INSERT`. Utilise `csv` pour les CSV et `sqlglot` en dialecte PostgreSQL pour le SQL. Ne lance aucune instruction provenant du fichier SQL. Signale les types d'expressions SQL non pris en charge. Montre les 3 premières lignes en masquant les noms et badges d'opérateur. Ne modifie pas les fichiers. Sépare code, sortie attendue et limites.

### Contrôle de l'inventaire

Comparer le résultat au tableau des sources (section 0) : **4 structures, 3 fichiers, 135 626 + 1 245 + 15 + 115 = 137 001 lignes**.

Si les chiffres diffèrent, examiner **avant de créer le schéma** :

- l'encodage ;
- les lignes CSV mal formées ;
- les variantes des fichiers.

### Exemple contrôlé : extraire les deux listes de lignes SQL

Cette fonction illustre la forme de la cellule à demander au LLM.

- Elle accepte **les littéraux présents dans `machine.sql`**.
- Elle échoue explicitement sur une expression calculée ou un `INSERT ... SELECT`.
- Les valeurs par défaut du DDL qui ne figurent pas dans un `INSERT` ne sont pas inventées.

```python
from pathlib import Path
import sqlglot
from sqlglot import exp

def lire_insert_values(path: Path) -> dict[str, list[dict[str, str | None]]]:
    resultat: dict[str, list[dict[str, str | None]]] = {}
    for instruction in sqlglot.parse(path.read_text(encoding="utf-8"), read="postgres"):
        if not isinstance(instruction, exp.Insert):
            continue  # BEGIN, CREATE TABLE, CREATE INDEX, COMMIT...
        if not isinstance(instruction.this, exp.Schema) or not isinstance(instruction.expression, exp.Values):
            raise ValueError("Seuls INSERT INTO table (colonnes) VALUES (...) sont acceptés")
        table = instruction.this.this.name
        colonnes = [col.name for col in instruction.this.expressions]
        for tuple_sql in instruction.expression.expressions:
            if not isinstance(tuple_sql, exp.Tuple) or len(tuple_sql.expressions) != len(colonnes):
                raise ValueError(f"Nombre de valeurs incohérent dans {table}")
            valeurs: list[str | None] = []
            for expression in tuple_sql.expressions:
                if isinstance(expression, exp.Null):
                    valeurs.append(None)
                elif isinstance(expression, exp.Boolean):
                    valeurs.append("true" if expression.this else "false")
                elif isinstance(expression, exp.Literal):
                    valeurs.append(str(expression.this))
                else:
                    raise ValueError(f"Expression SQL non prise en charge : {expression.sql()}")
            resultat.setdefault(table, []).append(dict(zip(colonnes, valeurs, strict=True)))
    return resultat

tables_sql = lire_insert_values(Path("datas/machine.sql"))
assert {nom: len(lignes) for nom, lignes in tables_sql.items()} == {"machine": 15, "maintenance": 115}
```

> ⚠️ Si une autre source SQL apparaît, ne pas adapter le parseur par devinette : décrire ses constructions (`COPY`, fonctions, `INSERT SELECT`, etc.) et faire valider une stratégie de lecture spécifique.

---

## 3. Décrire les tables avec SQLAlchemy, puis migrer avec Alembic

### Arborescence simple à faire produire

```text
projet/
├── datas/                         # copies des 3 sources
├── bronze/
│   ├── models.py                  # 4 modèles source + ingestion_batch
│   ├── infer.py                   # règles de typage et checksum
│   ├── ingest.py                  # fonctions d'ingestion appelées par le notebook
│   └── report.py                  # rapport Markdown
├── notebooks/01_bronze.ipynb      # cellules pédagogiques et appels
├── alembic/                       # migrations versionnées
├── alembic.ini
├── Makefile
├── pyproject.toml
└── .env                            # local, non versionné
```

### Les modèles (`bronze/models.py`)

- Créer `bronze/__init__.py`.
- Dans `models.py` : un `Base` commun, et `__table_args__ = {"schema": "bronze"}` pour tous les modèles.

Exemple réduit, **à étendre à toutes les colonnes** :

```python
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from sqlalchemy import CHAR, DateTime, ForeignKey, Integer, Numeric, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    pass

class IngestionBatch(Base):
    __tablename__ = "ingestion_batch"
    __table_args__ = {"schema": "bronze"}
    batch_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    total_duration: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))  # secondes
    status: Mapped[str] = mapped_column(Text, nullable=False)
    sources_summary: Mapped[str | None] = mapped_column(Text)  # JSON sérialisé

class Telemetry(Base):
    __tablename__ = "telemetry"
    __table_args__ = {"schema": "bronze"}
    batch_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("bronze.ingestion_batch.batch_id"), primary_key=True
    )
    source_record_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    row_checksum: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    completeness_ratio: Mapped[Decimal] = mapped_column(Numeric(6, 5), nullable=False)
    machine_id: Mapped[str | None] = mapped_column(Text)
    machine_id__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    machine_id__semantic: Mapped[str] = mapped_column(Text, nullable=False)
    temperature_c: Mapped[str | None] = mapped_column(Text)
    temperature_c__orthogonal: Mapped[str] = mapped_column(Text, nullable=False)
    temperature_c__semantic: Mapped[str] = mapped_column(Text, nullable=False)
    # Ajouter les 5 autres champs source et leurs 10 colonnes de type.
```

**Le registre `bronze.ingestion_batch` :**

| Colonne           | Contenu                                           |
| ----------------- | ------------------------------------------------- |
| `datetime`        | instant de début, en UTC                          |
| `ended_at`        | instant de fin, renseigné après traitement        |
| `total_duration`  | durée en secondes, renseignée après traitement    |
| `sources_summary` | résumé du lot, **par structure** (JSON sérialisé) |

`sources_summary` contient, pour chaque structure : début, fin, durée, lignes lues/insérées/échouées, encodage, taille et empreinte du fichier.

**Les quatre tables source :**

- Elles portent la même clé technique et **exactement trois colonnes par champ**.
- Pour `machine` et `maintenance`, prendre les colonnes **explicitement présentes dans les `INSERT`**.
- Les champs `created_at`, `updated_at` définis dans le DDL d'origine mais non fournis en entrée **ne sont pas** des valeurs source.

### 💬 Prompt 2 — modèles et migration

> À partir de l'inventaire validé, écris `bronze/models.py` en SQLAlchemy 2.x déclaratif, Python 3.13 typé. Crée `bronze.ingestion_batch`, `bronze.telemetry`, `bronze.releves_incidents`, `bronze.machine`, `bronze.maintenance`. Pour chaque colonne lue : `<nom> TEXT`, `<nom>__orthogonal TEXT NOT NULL`, `<nom>__semantic TEXT NOT NULL`. Ajoute `batch_id UUID` (FK), `source_record_index INTEGER`, `row_checksum CHAR(64)`, `completeness_ratio NUMERIC(6,5)` et la clé composée `(batch_id, source_record_index)`. Reprends tous les noms source, sans colonnes inventées, et refuse les collisions avec les noms techniques. Donne aussi une migration initiale Alembic qui crée le schéma `bronze` avant les tables. Ne lance pas `Base.metadata.create_all()` : seule Alembic applique les changements. Présente la liste exacte des tables et le nombre de colonnes prévu par table.

### Configurer Alembic

**Étape 1 — initialiser Alembic**

```bash
uv run alembic init alembic
```

**Étape 2 — adapter `alembic/env.py`**

- Importer **tous** les modèles afin de remplir `Base.metadata`.
- Remplacer `target_metadata = None` par `target_metadata = Base.metadata`.
- Limiter la comparaison de l'autogénération avec cette fonction :

```python
def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name in (None, "bronze")
    if type_ == "table":
        return (
            parent_names["schema_name"] == "bronze"
            and f"bronze.{name}" in target_metadata.tables
        )
    return True
```

Dans `run_migrations_online` :

1. Construire le moteur avec `create_engine(os.environ["DATABASE_URL"])`.
2. Passer sa connexion à `context.configure(connection=connection, target_metadata=target_metadata, include_schemas=True, include_name=include_name)`.
3. Conserver le bloc `with context.begin_transaction(): context.run_migrations()`.

À retenir :

- La fonction limite la comparaison aux tables attendues du schéma `bronze` ; elle évite de proposer la suppression des autres tables.
- Mettre l'URL dans l'environnement, pas dans `alembic.ini`.

**Étape 3 — créer la migration initiale, la relire, puis l'appliquer**

```bash
uv run --env-file .env alembic revision -m "create bronze tables"
# Dans upgrade() : op.execute("CREATE SCHEMA IF NOT EXISTS bronze"),
# puis op.create_table(...) pour les 5 modèles ; dans downgrade(),
# retirer les tables dans l'ordre inverse avant le schéma.
uv run --env-file .env alembic upgrade head
uv run --env-file .env alembic current
```

| Moment                              | Méthode                                                             |
| ----------------------------------- | ------------------------------------------------------------------- |
| Migration initiale (cet atelier)    | **manuelle** : évite le problème du schéma `bronze` encore absent   |
| Évolutions, une fois le schéma créé | `revision --autogenerate`, avec **revue humaine** du fichier généré |

> 🚫 Ne jamais copier le DDL de `machine.sql` dans une migration Bronze.

### Contrôle dans pgAdmin

Vérifier :

- la présence des cinq tables sous `bronze` ;
- le type PostgreSQL `text` de toutes les valeurs source ;
- l'absence de lignes avant l'ingestion.

---

## 4. Ajouter un Makefile lisible

> ⚠️ Les recettes sous chaque cible commencent par une **tabulation**. Adapter le nom du service `db` si le Compose du formateur utilise un autre nom.

```make
.PHONY: help install db-up db-down db-status migration migrate bronze bronze-check report notebook

help:
	@echo 'install | db-up | db-down | db-status | migration m="..." | migrate | bronze | bronze-check | report | notebook'

install:
	uv sync

db-up:
	docker compose up -d db

db-down:
	docker compose down

db-status:
	docker compose ps

migration:
	@test -n "$(m)" || (echo 'Usage: make migration m="description"'; exit 1)
	uv run --env-file .env alembic revision --autogenerate -m "$(m)"

migrate:
	uv run --env-file .env alembic upgrade head

bronze:
	uv run --env-file .env python -m bronze.ingest

bronze-check:
	uv run --env-file .env python -m bronze.ingest --check

report:
	uv run --env-file .env python -m bronze.report

notebook:
	uv run --env-file .env jupyter lab
```

### Rôle de chaque cible

| Commande                 | Ce qu'elle fait                                  |
| ------------------------ | ------------------------------------------------ |
| `make help`              | affiche la liste des cibles                      |
| `make install`           | installe les dépendances (`uv sync`)             |
| `make db-up`             | démarre le service `db` (PostgreSQL)             |
| `make db-down`           | arrête les conteneurs                            |
| `make db-status`         | affiche l'état des conteneurs                    |
| `make migration m="..."` | crée une migration par autogénération            |
| `make migrate`           | applique les migrations (`alembic upgrade head`) |
| `make bronze`            | lance l'ingestion                                |
| `make bronze-check`      | lance l'ingestion en mode contrôle (`--check`)   |
| `make report`            | génère le rapport                                |
| `make notebook`          | ouvre JupyterLab                                 |

### Ordre d'utilisation

1. `make install`
2. `make db-up`
3. `make migrate`
4. `make notebook`

À retenir :

- La première migration manuelle est créée par la commande de l'étape 3 ; la cible `migration` sert aux **évolutions**.
- Le notebook appelle les mêmes fonctions Python que `make bronze` : deux interfaces, **un seul** code d'ingestion.

---

## 5. Construire le notebook en cinq cellules avec le LLM

| Cellule | Sujet                                      | Prompt | Fichier produit                            |
| ------- | ------------------------------------------ | ------ | ------------------------------------------ |
| A       | Connexion et inventaire                    | 1      | —                                          |
| B       | Types proposés par colonne                 | 3      | `bronze/infer.py`                          |
| C       | Préservation, empreinte et complétude      | 4      | fonctions `checksum_row` et `completeness` |
| D       | Ingestion avec ORM, lots et erreurs        | 5      | `bronze/ingest.py`                         |
| E       | Contrôle, statistiques et rapport Markdown | 6      | `bronze/report.py`                         |

### Cellule A — connexion et inventaire

- Exécuter le **prompt 1** (section 2).
- Afficher quatre structures et leurs colonnes, le nombre de lignes et la taille/encodage de chaque fichier.
- Vérifier les résultats **avant** de demander la cellule B.

### Cellule B — types proposés par colonne

**💬 Prompt 3 :**

> Écris `bronze/infer.py` et une cellule d'inspection. Infère une seule paire `(type_orthogonal, type_semantic)` par colonne source à partir des noms et des valeurs, puis répète cette paire sur toutes les lignes Bronze de la colonne. Familles orthogonales : `int`, `float`, `bool`, `text` ; catégories sémantiques : `IDENTIFIER`, `NUMBER`, `DATETIME`, `CATEGORIAL`, `FREE_TEXT`, `UNKNOWN`. Ne convertis jamais la valeur conservée. Un `machine_id` reste un identifiant. Affiche pour chaque colonne : exemples non vides, hypothèse, proportion de valeurs compatibles et cas contradictoires. Si une colonne mélange des formats, propose `text` / `UNKNOWN` et demande validation humaine. Documente les règles et leur version. Donne des assertions pour `machine_id`, `timestamp`, `temperature_c`, `pieces_produced`.

Commencer avec des règles explicables :

| Indice observé           | Proposition                              |
| ------------------------ | ---------------------------------------- |
| nom en `_id`             | `IDENTIFIER`                             |
| date/heure reconnue      | `DATETIME` (famille `text`)              |
| texte entièrement entier | `int`                                    |
| nombre décimal           | `float`                                  |
| codes limités            | `CATEGORIAL`, **si le sens le confirme** |

- Échantillonner pour proposer, puis contrôler la compatibilité sur **toutes les valeurs non vides** de la source.
- Une valeur contradictoire ne doit pas être cachée par la majorité.

### Cellule C — préservation, empreinte et complétude

**💬 Prompt 4 :**

> Écris des fonctions pures `checksum_row(values: list[str | None]) -> str` et `completeness(values: list[str | None]) -> Decimal`. Pour SHA-256, sérialise la liste ordonnée avec `json.dumps(values, ensure_ascii=False, separators=(",", ":"))`, puis encode en UTF-8. Les seules valeurs source sont incluses ; `None`, `""`, `"0"`, `"001"` et `"NULL"` doivent rester distincts. Calcule la complétude sur le seul nombre de champs source non vides. Montre trois assertions et un exemple à 6/7. N'inclus ni `batch_id` ni les colonnes de types dans le hash.

> **Exemple à discuter :** une ligne `telemetry` avec une mesure vide et six champs présents vaut `6/7 ≈ 0,85714`, sans conclure que la mesure manquante est sans importance.

### Cellule D — ingestion avec ORM, lots et erreurs

**💬 Prompt 5 :**

> Implémente `bronze/ingest.py` et une cellule qui l'appelle. Génère `uuid4()` **une fois** par exécution ; crée d'abord `IngestionBatch(status="RUNNING", datetime=UTC now)`. Lis les CSV en flux avec `csv.DictReader` et `newline=""`, en refusant en-têtes dupliqués, colonnes manquantes ou lignes de largeur incorrecte ; lis les deux `INSERT` via le parseur de l'étape 2. N'exécute jamais le SQL source. Pour chaque ligne, instancie le modèle ORM correspondant, avec valeurs d'origine TEXT, 2 types inférés par champ, `source_record_index`, checksum et complétude. Insère par paquets de 1 000 objets maximum avec `Session.add_all()` puis `flush()` / `commit()` ; libère le paquet. Prends en charge `--check` sans écriture. Si un paquet échoue, annule **sa transaction**, puis rejoue ses lignes individuellement avec `Session.begin_nested()` (savepoint) pour relever les lignes fautives. Journalise source, table, rang, catégorie d'erreur et `batch_id` dans `artifacts/bronze/errors_<batch_id>.jsonl`, sans mot de passe ni texte libre sensible. Termine le registre par `SUCCEEDED`, `PARTIAL` ou `FAILED`, `ended_at`, `total_duration` en secondes, ainsi que début, fin, durée et compteurs de **chaque structure** dans `sources_summary`. Ne supprime ni ne déduplique de ligne. Refuse de déclarer `SUCCEEDED` si une ligne lue n'est ni insérée ni enregistrée comme erreur. Donne le code et explique les frontières de transaction.

**⚠️ Attention au `try/except` :**

- Sur PostgreSQL, après une erreur SQL dans une transaction, un simple `except` ne suffit pas à reprendre les insertions. Il faut `rollback()` du paquet ou un savepoint (`begin_nested`) pour une ligne.
- Pour 135 626 lignes, ne pas créer 135 626 savepoints en fonctionnement normal : essayer les paquets, puis isoler les erreurs seulement si nécessaire.
- Une exécution avec erreurs porte le statut `PARTIAL` et ne passe pas silencieusement à Silver.
- Une nouvelle exécution reçoit un **nouveau** `batch_id` ; rejouer sans le vouloir ne remplace pas l'ancien lot.

### Cellule E — contrôle, statistiques et rapport Markdown

**💬 Prompt 6 :**

> Écris `bronze/report.py` et une cellule de consultation. Pour un `batch_id` donné, génère `artifacts/bronze/rapport_<batch_id>.md`. Une section par table avec fichier d'origine, taille en octets, encodage, début, fin, durée, lignes lues, insérées, en erreur, nombre de champs source. Produis un dictionnaire avec nom, type PostgreSQL réel (`TEXT`), type orthogonal proposé, type sémantique proposé, non vides, vides ; pour les champs numériques interprétables seulement, min/max/moyenne/médiane de lecture, sans écrire les conversions en Bronze. Indique les règles de parsing, la version de checksum et les ambiguïtés. Compare pour chaque table `lues = insérées + erreurs` et les comptes PostgreSQL filtrés par `batch_id`. Masque les exemples de `operator_name`, `operator_badge` et `comment`. Ne prétends pas calculer une moyenne pour un identifiant ou une catégorie.

- Le rapport est une **lecture du lot réellement chargé**, pas seulement un portrait du CSV.
- Pour une valeur numérique absente, min/max/moyenne/médiane portent sur les valeurs convertibles **présentes** ; afficher `n` et le nombre de conversions impossibles.
- Une date peut avoir des bornes chronologiques après validation du format, mais pas de « moyenne de texte ».

---

## 6. Exemple de sortie pour `telemetry.csv`

- Les chiffres ci-dessous viennent du fichier de référence.
- Les dates et durées du lot sont **illustratives**, à remplacer par les valeurs de l'exécution réelle.
- L'encodage est détecté comme `US-ASCII` pour ce fichier, ce qui est compatible avec une lecture UTF-8.

```markdown
## bronze.telemetry

- Source : datas/telemetry.csv
- Taille : 8 323 471 octets ; encodage : US-ASCII (compatible UTF-8)
- batch_id : <UUID créé au lancement>
- Début / fin : <horodatages UTC relevés par le programme>
- Durée totale du lot : <secondes mesurées dans ingestion_batch>
- Lignes lues : 135 626 ; champs source : 7
- Lignes insérées : 135 626 ; erreurs : 0   # exemple d'une exécution réussie
- Règle checksum : SHA-256 / json-values-v1 ; champ technique conservé pour Silver

| Colonne           | SQL  | Orthogonal | Sémantique | Non vides | Vides |       Min |       Max |   Moyenne |   Médiane |
| ----------------- | ---- | ---------- | ---------- | --------: | ----: | --------: | --------: | --------: | --------: |
| machine_id        | TEXT | text       | IDENTIFIER |   135 626 |     0 |         — |         — |         — |         — |
| timestamp         | TEXT | text       | DATETIME   |   135 626 |     0 |         — |         — |         — |         — |
| temperature_c     | TEXT | float      | NUMBER     |   134 732 |   894 |    32,000 |    80,000 |    48,183 |    48,055 |
| pressure_bar      | TEXT | float      | NUMBER     |   134 631 |   995 |   159,982 |   215,814 |   199,770 |   199,866 |
| voltage_mean_v    | TEXT | float      | NUMBER     |   135 626 |     0 |   220,900 |   242,000 |   227,631 |   227,420 |
| rotation_mean_rpm | TEXT | float      | NUMBER     |   134 668 |   958 | 1 100,000 | 1 900,000 | 1 589,205 | 1 590,370 |
| pieces_produced   | TEXT | int        | NUMBER     |   135 626 |     0 |         0 |       114 |    49,533 |        49 |

Complétude : 132 798 lignes à 7/7 ; 2 809 à 6/7 ; 19 à 5/7.
Lignes comportant au moins un champ vide : 2 828.
```

Notes de lecture :

- **`timestamp`** : on peut ajouter séparément les bornes chronologiques observées (`2025-06-01 00:00:00` à `2026-06-08 23:00:00`), en précisant que le fuseau de ces textes n'est **pas indiqué dans le CSV**.
- **`pieces_produced`** : la colonne a une moyenne décimale bien qu'elle contienne des entiers.
- Un autre jeu de fichiers ou une autre règle d'absence exige un nouveau rapport ; ne pas recopier ces chiffres comme s'ils provenaient du lot exécuté en classe.

---

## 7. Petits contrôles à faire exécuter en classe

1. **Inspection** — dans pgAdmin, compter les lignes par `batch_id` de chaque table.
   - Résultat attendu pour un chargement complet des sources de référence : `135626`, `1245`, `15`, `115`.
   - Comparer avec `bronze.ingestion_batch.sources_summary`.
2. **Fidélité** — vérifier que :
   - la première température est `"46.348"` en `TEXT` ;
   - `""` reste `""` pour un champ CSV vide ;
   - un `NULL` SQL de `maintenance.related_incident_id` reste SQL `NULL`.
3. **Empreinte**
   - Calculer deux fois le checksum de la même liste de valeurs source : il est identique même si le `batch_id` diffère.
   - Modifier `"001"` en `"1"` : l'empreinte change.
4. **Erreur volontaire en environnement d'exercice**
   - Provoquer une ligne de largeur CSV incorrecte sur une copie de travail.
   - Constater `PARTIAL` ou `FAILED`, la ligne signalée et l'absence de succès trompeur.
   - Restaurer la source pour le lot suivant.
5. **Question métier**
   - Pourquoi une température absente ne doit-elle pas automatiquement devenir `0` avant la prédiction d'une panne à 48 h ?
   - Quel effet aurait une réingestion du même fichier sur les doublons potentiels ?

### Critère de passage vers Silver

- rapport présent ;
- comptes cohérents ;
- définitions de checksum et d'absence connues ;
- erreurs explicites ;
- hypothèses de types relues.

Ce que feront les couches suivantes :

- **Silver** peut alors convertir les textes, arbitrer les absences et les duplications, en gardant `batch_id`, `source_record_index` et `row_checksum` comme liens vers Bronze.
- **Gold** construira ensuite les séries de télémétrie sur 48 h par machine et la cible d'arrêt non planifié, sans faire passer la date d'ingestion pour la date de mesure.

---

## Références techniques

- **uv** : [projets et dépendances](https://docs.astral.sh/uv/guides/projects/) · [chargement d'un `.env`](https://docs.astral.sh/uv/concepts/configuration-files/)
- **SQLAlchemy** : [dialecte PostgreSQL avec psycopg](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html) · [sessions et savepoints](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html)
- **Alembic** : [tutoriel](https://alembic.sqlalchemy.org/en/latest/tutorial.html) · [limites de l'autogénération](https://alembic.sqlalchemy.org/en/latest/autogenerate.html)
- **Python** : [module `csv`](https://docs.python.org/3/library/csv.html)
- **pandas** : [`read_csv` et valeurs manquantes](https://pandas.pydata.org/docs/reference/api/pandas.read_csv.html)
- **SQLGlot** : [documentation](https://sqlglot.com/)
