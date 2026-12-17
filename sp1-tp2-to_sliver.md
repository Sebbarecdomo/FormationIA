# Atelier Indusense — construire le Silver en 3FN, qualifier les données, puis décider des imputations

- **Public :** stagiaires ML Engineer
- **Prérequis :** Bronze chargé dans PostgreSQL selon [l'atelier précédent](sp1-tp1-bronze-pgsql.md) · Python 3.13+ · `uv` · SQLAlchemy · Alembic · pgAdmin
- **But :** produire un Silver **traçable** et **utilisable**, sans faire disparaître les questions métier
- **Esprit :** le modèle proposé est volontairement simple : les stagiaires le complètent et motivent leurs choix

---

## Sommaire

0. [Le contrat de départ et les deux temps de l'atelier](#0-le-contrat-de-départ-et-les-deux-temps-de-latelier)
1. [Comprendre la 3FN sur un exemple de machines](#1-comprendre-la-3fn-sur-un-exemple-de-machines)
2. [Écrire le registre des transformations avant de convertir](#2-écrire-le-registre-des-transformations-avant-de-convertir)
3. [Déduplication : une décision métier](#3-déduplication--une-décision-métier-pas-une-commande-automatique)
4. [Voir les valeurs atypiques : boxplots](#4-voir-les-valeurs-atypiques--boxplots-puis-retour-au-temps)
5. [Isoler les absences et les échecs de conversion](#5-isoler-les-absences-et-les-échecs-de-conversion)
6. [La remise obligatoire avant l'imputation](#6-la-remise-obligatoire-avant-de-passer-à-limputation)
7. [Choisir une stratégie d'imputation : cas Indusense](#7-choisir-ensuite-une-stratégie-dimputation--cas-indusense)
8. [Raccourcis Makefile et exemple de sortie](#8-ajouter-les-raccourcis-au-makefile-et-montrer-une-sortie)
9. [Déroulé court et vérifications](#9-déroulé-court-de-latelier-et-vérifications)

---

## 0. Le contrat de départ et les deux temps de l'atelier

### Ce que contient le Bronze

| Élément                   | Contenu                                                          |
| ------------------------- | ---------------------------------------------------------------- |
| **Tables**                | 4 tables sources + 1 registre d'ingestion                        |
| **Valeurs source**        | Conservées **en texte**                                          |
| **Métadonnées par ligne** | Types inférés, `batch_id`, position source, checksum, complétude |

**Avant de commencer :** choisir explicitement les `batch_id` à lire et vérifier leur statut.

> ⚠️ Un lot `PARTIAL` demande une **décision** : il ne devient pas automatiquement un Silver complet.

### Les deux temps

**Temps A — Structurer et qualifier**

- *Question :* « Que savons-nous, qu'avons-nous transformé, quels cas sont discutables ? »
- *Résultat attendu :*
  - modèle relationnel 3FN ;
  - champs typés ;
  - journal de transformations ;
  - décisions sur les doublons ;
  - boxplots ;
  - registres des valeurs manquantes et atypiques.

**Temps B — Décider d'une estimation**

- *Question :* « Pour quels usages une valeur absente peut-elle être estimée, avec quelles informations ? »
- *Résultat attendu :*
  - politique d'imputation motivée ;
  - exemples Indusense ;
  - valeurs estimées **séparées** des mesures ;
  - validation avant Gold.

> 🛑 **Arrêt pédagogique entre A et B :** rendre tous les artefacts du temps A **avant** de remplacer le moindre `NULL`.
> Un Silver peut parfaitement contenir des mesures absentes, expliquées et exploitables selon les usages.

---

## 1. Comprendre la 3FN sur un exemple de machines

La **troisième forme normale (3FN)** consiste ici à ranger chaque fait **selon l'objet qu'il décrit** :

| Objet décrit              | Exemples de faits                       |
| ------------------------- | --------------------------------------- |
| Une **observation**       | Une mesure de température, de pression… |
| Une **machine**           | Son modèle, sa ligne de production      |
| Un **événement distinct** | Une intervention, un incident           |

**Pourquoi ?** Une table unique qui répéterait `model`, `production_line` et `location` sur chaque mesure multiplierait les copies et rendrait une correction difficile.

### Les tables Silver proposées

Vue d'ensemble :

| Table Silver              | Clé                                             | Relation                      |
| ------------------------- | ----------------------------------------------- | ----------------------------- |
| `silver.machine`          | `machine_code` unique                           | —                             |
| `silver.telemetry`        | `telemetry_id`                                  | FK `machine_code` → `machine` |
| `silver.incident`         | `incident_id`                                   | FK `machine_code` → `machine` |
| `silver.maintenance`      | `maintenance_id`                                | FK `machine_code` → `machine` |
| `silver.telemetry_source` | couple `(batch_id, source_record_index)` unique | FK `telemetry_id`             |

Détail de chaque table :

**`silver.machine`**

- *Représente :* une machine du référentiel.
- *Quelques colonnes :* `model`, `production_line`, `location`, `criticality`, capacités.
- *À savoir :* `machine_code` vient de `bronze.machine`.

**`silver.telemetry`**

- *Représente :* une observation typée.
- *Quelques colonnes :* `observed_at_local`, `temperature_c`, `pressure_bar`, `voltage_mean_v`, `rotation_mean_rpm`, `pieces_produced`.
- *À savoir :* le `machine_id` de la source est **rapproché** du `machine_code` du référentiel après contrôle.

**`silver.incident`**

- *Représente :* un incident rapporté.
- *Quelques colonnes :* date/heure, `severity`, `shift`, drapeaux `type_*`.
- *À savoir :* sa gravité et ses drapeaux ne constituent pas automatiquement une « panne non planifiée ».

**`silver.maintenance`**

- *Représente :* une intervention.
- *Quelques colonnes :* `maintenance_at`, `maintenance_type`, `duration_hours`, `related_incident_id`.
- *À savoir :* le lien vers un incident est facultatif et doit être vérifié avant de poser une FK.

**`silver.telemetry_source`**

- *Représente :* le lien entre chaque observation Silver et sa ou ses lignes Bronze.
- *Quelques colonnes :* `row_checksum`.
- *À savoir :* le couple `(batch_id, source_record_index)` est unique pour cette source. Une éventuelle consolidation conserve **toutes** ses sources.

### Points d'attention sur les clés

- `telemetry_id` est une clé **technique**.
- **Ne pas** poser d'emblée `UNIQUE(machine_code, observed_at_local)` : ce couple se répète effectivement dans la source. Le métier doit dire s'il s'agit de mesures distinctes, de réémissions ou de copies.
- Une table de décisions pourra ensuite justifier la règle de consolidation.
- Pour les **autres tables** aussi, prévoir un lien vers leurs lignes Bronze (l'exemple ne détaille que la télémétrie).

### Exercice 3FN (2 minutes)

1. **Où placer `model` si une machine a 8 000 mesures ?**
   - Dans `silver.machine`, **une fois** par machine.
2. **Où placer `temperature_c` ?**
   - Dans `silver.telemetry`, pour **chaque** observation.
3. **Et l'identité de l'opérateur, si elle est utile ?**
   - Vérifier la dépendance `operator_badge → operator_name`, puis envisager une table opérateur distincte **à accès restreint**.
   - Pour l'analyse Silver, éviter de recopier nom, badge et commentaire libre sans besoin démontré.

### Un modèle SQLAlchemy minimal à étendre

- Les quatre modèles source du Bronze **ne changent pas**.
- Ajouter les modèles Silver dans `silver/models.py` et les importer dans le `Base.metadata` commun.
- Cet extrait montre la relation machine → télémétrie et les types ; il **ne résout pas** les doublons ni le fuseau horaire.

```python
from datetime import datetime
from decimal import Decimal
from sqlalchemy import DateTime, ForeignKey, Identity, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column
from bronze.models import Base

class Machine(Base):
    __tablename__ = "machine"
    __table_args__ = {"schema": "silver"}
    machine_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    model: Mapped[str | None] = mapped_column(String(32))
    production_line: Mapped[str | None] = mapped_column(String(16))
    location: Mapped[str | None] = mapped_column(String(16))
    criticality: Mapped[str | None] = mapped_column(String(8))
    # À étendre : capacités, date de mise en service, règles de nullabilité.

class Telemetry(Base):
    __tablename__ = "telemetry"
    __table_args__ = {"schema": "silver"}
    telemetry_id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    machine_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("silver.machine.machine_code"), nullable=False
    )
    observed_at_local: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    temperature_c: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    pressure_bar: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    # À étendre : tension, rotation, pièces produites, état de qualité.
```

### Le piège du fuseau horaire

| Source           | Format de date        | Fuseau                        |
| ---------------- | --------------------- | ----------------------------- |
| `telemetry.csv`  | `2025-06-01 00:00:00` | ❌ **Aucun** fuseau explicite |
| `maintenance_at` | Date avec décalage    | ✅ Décalage explicite         |

- Le modèle nomme donc la colonne `observed_at_local` et ne lui attribue **pas** arbitrairement UTC.
- Rapprocher télémétrie et maintenance exige une **règle métier de fuseau**.
- Une fois cette règle établie, une migration et une transformation versionnée pourront produire un instant UTC.

### 💬 Prompt 1 — modèle et dépendances fonctionnelles

> À partir de `bronze.machine`, `bronze.telemetry`, `bronze.releves_incidents` et `bronze.maintenance`, propose un modèle Silver en 3FN. Commence par `Machine` et `Telemetry`, puis complète `Incident`, `Maintenance` et les tables de traçabilité. Pour chaque table, donne la granularité d'une ligne, la clé primaire, les clés étrangères, les attributs qui en dépendent et les règles qui restent à faire confirmer. `machine_id` dans la télémétrie correspond possiblement à `machine_code` dans le référentiel : vérifie les valeurs avant toute FK. N'invente ni fuseau ni unicité machine-heure. Garde des liens vers `(batch_id, source_record_index, row_checksum)` du Bronze ; une ligne Silver consolidée peut avoir plusieurs sources. Produis des modèles SQLAlchemy 2.x typés et une migration Alembic à relire avant application. N'écris aucune imputation.

### Migration : ajouter Silver sans toucher à Bronze

**Étapes :**

1. Créer `silver/__init__.py`.
2. Importer les modèles Silver dans `alembic/env.py`.
3. Étendre le filtre `include_name` de l'atelier Bronze pour qu'il inclue **les deux schémas** `bronze` et `silver` (sinon l'autogénération ne voit pas correctement le Silver).

```python
SCHEMAS = {"bronze", "silver"}

def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name in (None, *SCHEMAS)
    if type_ == "table":
        schema = parent_names["schema_name"]
        return schema in SCHEMAS and f"{schema}.{name}" in target_metadata.tables
    return True
```

Quelle méthode selon la situation :

- **Première migration** (le schéma `silver` n'existe pas) → migration **manuelle** : d'abord `op.execute("CREATE SCHEMA IF NOT EXISTS silver")`, puis les tables et leurs FK.
- **Modifications suivantes** → `make migration m="..."`, puis **relire** le fichier produit, puis `make migrate`.
- **Après chaque migration** → vérifier dans pgAdmin que les tables Bronze et leurs volumes n'ont **pas changé**.
- **Contraintes d'unicité métier** → ajoutées **seulement après** la décision de déduplication.

---

## 2. Écrire le registre des transformations avant de convertir

### Trois mots souvent confondus

**1. Normalisation relationnelle**

- *Ici, en Silver :* organiser les tables en 3FN.
- *Exemple :* `model` dans `machine`, pas répété sur `telemetry`.

**2. Normalisation / standardisation des valeurs**

- *Ici, en Silver :* unifier les écritures et les unités **selon des règles explicites**.
- *Exemple :* `" high " → "HIGH"` pour `criticality`, si c'est bien le même code.

**3. Mise à l'échelle pour le ML**

- *Ici, en Silver :* ajuster un `StandardScaler`, `MinMaxScaler`, etc.
- *Exemple :* à réserver au pipeline Gold/modèle, après le découpage temporel du train. **Ce n'est pas le nettoyage Silver.**

### Le registre des règles

Créer `config/silver/rules.yml` (ou un document équivalent) et un **journal de transformations**. Chaque règle contient :

- identifiant / version ;
- source ;
- colonne cible ;
- condition ;
- avant / après ;
- nombre de lignes touchées ;
- échecs ;
- justification ;
- validation métier.

> ⚠️ **Ne pas piloter le pipeline avec un prompt libre au moment de l'exécution.** Le LLM aide à écrire des règles **déterministes**, que l'on versionne et teste ensuite.

### Ordre des transformations

| Ordre | Sujet            | Exemple issu des sources                                  |
| ----: | ---------------- | --------------------------------------------------------- |
|     1 | Type et absence  | `temperature_c` en texte, `""` présent dans le CSV        |
|     2 | Temps            | `date` + `time` de l'incident ; `timestamp` de télémétrie |
|     3 | Identifiants     | `machine_id` CSV / `machine_code` SQL                     |
|     4 | Catégories       | `criticality`, `maintenance_type`, `shift`                |
|     5 | Unités et bornes | °C, bar, V, tr/min ; durée en heures                      |
|     6 | Confidentialité  | `operator_name`, `operator_badge`, `comment`              |

Décision et preuve attendue pour chaque étape :

1. **Type et absence** — `Decimal` ou `NUMERIC` si convertible ; `""` devient `NULL` Silver et reste accessible dans Bronze. Journaliser les échecs.
2. **Temps** — fusionner uniquement les deux champs de l'incident selon leur format ; conserver la provenance ; documenter le fuseau **avant** de les comparer à `maintenance_at`.
3. **Identifiants** — contrôler la correspondance et les valeurs orphelines ; créer la FK après validation.
4. **Catégories** — supprimer les espaces et harmoniser la casse si la nomenclature le permet ; garder une table de correspondance anciens/nouveaux codes.
5. **Unités et bornes** — confirmer unités et domaines physiques avec le métier ; signaler les valeurs impossibles **sans effacer** les pics rares.
6. **Confidentialité** — accès restreint et données minimales dans Silver ; ne pas exposer les textes personnels dans les exemples ou graphiques.

### 💬 Prompt 2 — règles exécutables

> Produis un contrat `config/silver/rules.yml` à partir des quatre tables Bronze, puis des fonctions Python pures pour convertir les textes et journaliser les échecs par source, lot et position. Commence par `machine_code`, `observed_at_local`, `temperature_c`, `pressure_bar`. Ne convertis pas un identifiant en nombre ; ne transforme pas `"NA"` ou `"0"` en absence sans règle validée. Une conversion impossible crée un cas à examiner, avec la valeur Bronze et son motif ; ne la remplace pas par zéro. Montre un avant/après et les assertions qui prouvent que `"46.348"` devient une mesure numérique et qu'une chaîne vide devient `NULL` seulement dans Silver.

---

## 3. Déduplication : une décision métier, pas une commande automatique

### Les chiffres du fichier de référence (télémétrie)

| Indicateur                                                  |      Valeur |
| ----------------------------------------------------------- | ----------: |
| Lignes de télémétrie                                        | **135 626** |
| Couples distincts `(machine_id, timestamp)`                 | **134 280** |
| Groupes ayant plusieurs lignes                              |   **1 340** |
| … dont doubles                                              |       1 334 |
| … dont triples                                              |           6 |
| Lignes supplémentaires (par rapport à une ligne par couple) |   **1 346** |
| Copies strictement identiques (règle `json-values-v1`)      |       **0** |

**Exemple :** le premier couple répété présente deux températures différentes : `46.348` et `46.332`.

> ℹ️ Ces chiffres décrivent le **fichier**. Les comptages du Bronze peuvent changer si plusieurs lots sont chargés.

### Que faire selon ce qu'on observe

**1. Même checksum et mêmes valeurs, y compris entre lots**

- *Exemple :* même CSV réingéré.
- *Question au métier :* une seule observation source a-t-elle été livrée deux fois ?
- *Décision possible :* n'en garder qu'une représentation analytique ; inscrire **toutes** les lignes Bronze dans le registre de copies.

**2. Même machine et heure, valeurs différentes**

- *Exemple :* `MACH-01`, `00:00`, `46.348` et `46.332` °C.
- *Question au métier :* deux capteurs, deux acquisitions, réémission corrigée, ou agrégation horaire ?
- *Décision possible :* conserver les deux en attente ; si une moyenne est validée, calculer une seule valeur avec effectif et provenance complète.

**3. Même `incident_id`, descriptions ou statuts différents**

- *Exemple :* signalement modifié.
- *Question au métier :* le second enregistrement corrige-t-il le premier ? Comment l'identifier ?
- *Décision possible :* résoudre selon la règle de version confirmée, ou garder le conflit en revue.

**4. Même `maintenance_id`**

- *Exemple :* intervention répétée dans deux lots.
- *Question au métier :* réingestion ou mise à jour réelle ?
- *Décision possible :* comparer les champs et la chronologie de la source avant de remplacer quoi que ce soit.

### Règles à respecter

> 🚫 **Pas de `drop_duplicates(subset=["machine_id", "timestamp"])` ni de « garder le dernier » sans justification.**

- Le checksum porte sur les **valeurs source**, pas sur l'identité d'un événement métier : confronter les colonnes et le périmètre du hash.
- Prévoir deux registres : `copies_exactes` et `conflits`.
- Chaque groupe reçoit une décision parmi :

| Décision                  | Sens                                                |
| ------------------------- | --------------------------------------------------- |
| `retenu`                  | La ligne est publiée telle quelle                   |
| `consolidé`               | Plusieurs lignes fusionnées selon une règle validée |
| `en attente`              | Pas encore de décision métier                       |
| `exclu pour usage précis` | Écartée d'un usage donné, pas supprimée             |

- Dans `silver.telemetry_source`, toutes les lignes ayant contribué à une consolidation pointent vers le **même** `telemetry_id`.
- Les lignes en attente restent **traçables**, même si elles ne sont pas publiées dans la vue analytique.

### 💬 Prompt 3 — analyse avant déduplication

> Écris une cellule qui groupe la télémétrie Bronze par `(machine_id, timestamp)` et, séparément, par `row_checksum` vérifié avec les valeurs d'origine. Affiche groupes simples/doubles/triples, exemples de groupes divergents, comparaison dans et entre les `batch_id`. N'élimine aucune ligne. Produis un registre CSV avec `batch_id`, `source_record_index`, clé candidate, checksum, statut provisoire et question métier, sans exposer de données personnelles d'incident. Ajoute une fonction de consolidation **désactivée par défaut** qui ne s'applique qu'après validation d'une règle nommée et versionnée.

---

## 4. Voir les valeurs atypiques : boxplots, puis retour au temps

Un **boxplot** (« boîte à moustaches ») montre la médiane, les quartiles et les points éloignés d'une distribution.

- **Un point éloigné est un candidat à examiner, pas une erreur** : une température élevée peut annoncer la panne que nous voulons prédire.
- **Comparer des machines de même modèle ou régime** : une distribution globale peut mélanger plusieurs situations.
- **Une variable par graphique** : les unités diffèrent (°C, bar, tr/min) ; les mettre sur le même axe serait trompeur.

Ajouter la dépendance graphique :

```bash
uv add matplotlib
```

Puis construire une cellule depuis la table Silver **déjà typée** :

```python
import os
import pandas as pd
import matplotlib.pyplot as plt
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["DATABASE_URL"])
sql = text("""
    SELECT t.machine_code, t.observed_at_local, m.model,
           t.temperature_c, t.pressure_bar, t.rotation_mean_rpm
    FROM silver.telemetry AS t
    JOIN silver.machine AS m USING (machine_code)
""")
with engine.connect() as conn:
    donnees = pd.read_sql(sql, conn)

fig, ax = plt.subplots(figsize=(9, 4))
donnees.boxplot(column="temperature_c", by="model", ax=ax)
fig.suptitle("")
ax.set(title="Température par modèle", xlabel="Modèle", ylabel="°C")
fig.tight_layout()
plt.show()
```

Reproduire **séparément** pour `pressure_bar` et `rotation_mean_rpm`.

### Pour chaque point signalé

1. Revenir à sa machine et à son horodatage.
2. Tracer la courbe des **48 h précédentes**.
3. Remonter à la ligne Bronze.
4. Lui attribuer un statut :

| Statut                          | Sens                                                    |
| ------------------------------- | ------------------------------------------------------- |
| `suspect_statistique`           | Éloigné de la distribution, sans preuve d'erreur        |
| `impossible_selon_regle_metier` | Contredit une règle physique ou métier validée          |
| `plausible_a_conserver`         | Valeur rare mais crédible (peut-être un signe de panne) |
| `en_attente`                    | Décision pas encore prise                               |

> 🚫 Le boxplot ne **supprime**, n'**écrête** et n'**impute** aucune valeur.

### 💬 Prompt 4 — visualisation et registre

> Produis un boxplot par modèle pour température, pression et rotation, un graphique par variable et avec effectifs visibles. Pour les candidats éloignés (règle IQR de visualisation, versionnée), génère un registre avec `telemetry_id`, machine, date, variable, valeur, bornes du groupe et statut `à examiner`. Ajoute une courbe des 48 h **passées** pour un cas choisi. Ne supprime aucune observation sur la seule base du boxplot ; distingue valeur impossible selon une règle validée et pic rare potentiellement annonciateur de panne.

---

## 5. Isoler les absences et les échecs de conversion

### Un `NULL` n'a pas toujours la même cause

| Origine du `NULL` Silver  | Exemple                                                  |
| ------------------------- | -------------------------------------------------------- |
| Champ CSV vide            | `""` dans `telemetry.csv`                                |
| `NULL` SQL d'origine      | Valeur absente dans la base source                       |
| Code d'absence **validé** | Un code que le métier a confirmé comme « pas de mesure » |
| Conversion échouée        | Texte impossible à convertir en nombre                   |

Ces causes ne signifient **pas** la même chose. On les conserve donc dans un **registre de manquants** séparé.

### Contenu du registre de manquants

- lien ligne Silver + Bronze ;
- colonne concernée ;
- valeur source ;
- cause (connue ou à confirmer) ;
- durée de la séquence manquante ;
- machine ;
- période ;
- `batch_id` ;
- statut métier.

> ℹ️ Le nom de la colonne est une **donnée** du registre. Ne multiplier les colonnes techniques du modèle que si elles servent vraiment aux usages.

```python
mesures = ["temperature_c", "pressure_bar", "rotation_mean_rpm"]
manquants = donnees.loc[donnees[mesures].isna().any(axis=1)].copy()
manquants["colonnes_absentes"] = manquants[mesures].apply(
    lambda ligne: [c for c in mesures if pd.isna(ligne[c])], axis=1
)
print(manquants.groupby("machine_code")[mesures].apply(lambda x: x.isna().sum()))
```

### Ce qu'il faut compter

Compter **lignes concernées** et **cellules manquantes** par colonne, machine, lot et période.

Valeurs vides dans le **fichier Bronze de référence** :

| Colonne             | Valeurs vides |
| ------------------- | ------------: |
| `temperature_c`     |           894 |
| `pressure_bar`      |           995 |
| `rotation_mean_rpm` |           958 |

> ⚠️ Ces chiffres **ne sont pas les comptes Silver** après une éventuelle consolidation.

- Repérer les **séquences consécutives** : « un point isolé » et « un capteur absent pendant douze heures » appellent des décisions différentes.
- Une absence peut elle-même être un **indice** de panne de capteur ou d'arrêt machine.

### 💬 Prompt 5 — isoler sans remplir

> Génère une cellule et `silver/missing.py` qui listent les `NULL` Silver, les conversions en échec et les absences d'origine séparément. Produit un registre avec lien Bronze, machine, instant, variable, cause, longueur de la séquence et décision à demander. Affiche un graphique des manquants par machine et période, sans afficher de noms d'opérateurs. Vérifie que le nombre de lignes avec au moins une absence n'est pas confondu avec la somme des cellules absentes. Ne réalise aucune imputation à ce stade.

---

## 6. La remise obligatoire avant de passer à l'imputation

Placer les sorties d'une construction dans `artifacts/silver/<silver_run_id>/`, avec un **manifeste** contenant :

- `batch_id` Bronze utilisés ;
- version des règles ;
- commit ou version du code ;
- dates de traitement ;
- état de publication.

### Les artefacts à rendre

Pour chaque artefact, ce qu'il doit permettre de vérifier :

1. **Schéma 3FN + dictionnaire Silver** — granularité, PK/FK, unités, types, règle de rapprochement `machine_id` / `machine_code`, questions ouvertes.
2. **Migration Alembic relue** — création de `silver` sans modification du Bronze ; tables et contraintes réellement appliquées.
3. **Journal des transformations** — avant/après, règle/version, nombre de conversions réussies et ratées, décisions métier.
4. **Registres des copies et conflits** — clés candidates, checksums, groupes répétés, décision et lien vers **toutes** les lignes Bronze.
5. **Boxplots et registre d'atypies** — groupe comparé, bornes utilisées, effectif, courbe temporelle pour les cas examinés ; aucun effacement automatique.
6. **Registre des absences** — causes distinctes, volumes par machine/variable/période, séquences et questions métier.
7. **Bilan de rapprochement** — par table et par lot : lignes Bronze lues, Silver retenues, sources d'une consolidation, copies, conflits, échecs et lignes en attente ; expliquer chaque écart sans double comptage.
8. **Liste de questions et décisions métier** — propriétaire de la réponse, hypothèse, date de validation, effets éventuels sur Silver et Gold.

### Contrôle simple

- 15 machines dans le référentiel ne prouvent **pas** que toutes les `machine_id` des autres sources s'y trouvent.
- Lister les **orphelins** avant d'ajouter la FK.
- Aucun résultat ne doit disparaître à cause d'un `JOIN` interne non vérifié.
- Le Silver peut rester **« en revue »** tant que le fuseau ou les groupes de doublons ne sont pas décidés.

---

## 7. Choisir ensuite une stratégie d'imputation : cas Indusense

### Ce que signifie « imputer »

**Imputer** = écrire une **estimation**. Ni le Bronze ni l'observation originale Silver ne sont réécrits comme si l'estimation avait été mesurée.

- **Estimation séparée de la mesure** : par exemple `silver.measurement_estimate(telemetry_id, variable, estimated_value, method, rule_version, decided_at, evidence)`, ou une vue dérivée.
- **Disponible après validation** : l'estimation n'est utilisable qu'une fois sa règle validée.
- **Toujours signalée** : un indicateur `was_missing` et la source de l'estimation accompagnent tout usage aval.

> ℹ️ Les mini-tableaux ci-dessous sont **inventés pour discuter la méthode**, avec les variables du projet. Les valeurs et états de machine ne figurent pas dans les CSV livrés.

### Cas A — Alerte à 08:00

| Heure | Machine   | `temperature_c` |
| ----- | --------- | --------------: |
| 07:58 | `MACH-01` |              70 |
| 07:59 | `MACH-01` |              71 |
| 08:00 | `MACH-01` |          `NULL` |

- **Question métier :** la température varie-t-elle lentement ? Mesure reçue avant 08:00 ? Durée maximale acceptable ?
- **Option :** **dernière valeur connue** `71`, avec âge `1 min`, si la machine reste dans le même état et si le métier valide le seuil. Sinon laisser vide / s'abstenir.
- **À éviter :** utiliser une valeur reçue **après** 08:00.

### Cas B — Rapport historique

| Heure | `temperature_c` |
| ----- | --------------: |
| 10:00 |              70 |
| 10:01 |          `NULL` |
| 10:02 |              74 |

- **Question métier :** l'état était-il stable ? Le rapport est-il rétrospectif ?
- **Option :** **interpolation** `72` pour décrire le passé, si le trou est court et encadré par deux mesures comparables.
- **À éviter :** faire entrer `74` (10:02) dans une alerte qu'on prétendait produire à 10:01.

### Cas C — Pression absente pendant un arrêt planifié confirmé

| État machine              | `pressure_bar` |
| ------------------------- | -------------- |
| Arrêt planifié (confirmé) | `NULL`         |

- **Question métier :** la pression est-elle définie et mesurée à l'arrêt ?
- **Option :** **laisser `NULL`**, noter « sans objet à l'arrêt » si le métier le confirme ; filtrer l'état dans un Gold limité à la marche.
- **À éviter :** décréter `0 bar` sans mesure ni convention métier.

### Cas D — Une température manque dans un groupe de même modèle/régime

| Machine   | `temperature_c` |
| --------- | --------------: |
| Machine 1 |              68 |
| Machine 2 |              70 |
| Machine 3 |              72 |
| Machine 4 |          `NULL` |

- **Question métier :** les machines, unités, charges et périodes sont-elles vraiment comparables ?
- **Option :** **médiane par groupe** `70` pour une vue descriptive validée ; pour un modèle ML, calculer la médiane sur le **train seulement**.
- **À éviter :** mélanger des modèles ou effacer une surchauffe locale.

### Cas E — Le capteur cesse de répondre après une hausse de rotation

| Heure | `rotation_mean_rpm`   |
| ----- | --------------------- |
| t     | normale               |
| t + 1 | en hausse             |
| t + 2 | `NULL` (capteur muet) |

- **Question métier :** le trou est-il lié à la panne recherchée ? Une autre mesure indépendante existe-t-elle ?
- **Option :** **conserver l'absence**, avec indicateur de capteur indisponible ; retour métier, ou abstention du modèle si la variable est indispensable.
- **À éviter :** imputer la médiane « normale » et faire disparaître le signal.

### Cas F — `maintenance_type` absent ou code inconnu

- **Question métier :** peut-on retrouver l'ordre de travail ?
- **Option :** **catégorie `INCONNU` dans une vue d'analyse**, sans remplacer le texte initial ; corriger si une preuve est retrouvée.
- **À éviter :** choisir le type le plus fréquent sans justification.

### Cas G — Label « panne dans 48 h » encore non vérifié

- **Question métier :** la fenêtre de 48 h et le délai de consolidation sont-ils achevés ?
- **Option :** **aucune imputation du label** ; garder la ligne pour plus tard, hors entraînement supervisé actuel.
- **À éviter :** transformer « pas encore signalé » en `0` définitif.

### Récapitulatif des 7 cas

| Cas | Situation                        | Décision type                                  |
| --- | -------------------------------- | ---------------------------------------------- |
| A   | Alerte temps réel, trou de 1 min | Dernière valeur connue (si validé)             |
| B   | Rapport historique, trou court   | Interpolation rétrospective                    |
| C   | Arrêt planifié                   | Laisser `NULL` (« sans objet »)                |
| D   | Groupe homogène                  | Médiane du groupe (train seulement pour le ML) |
| E   | Capteur muet avant panne         | Conserver l'absence                            |
| F   | Catégorie absente                | `INCONNU` en vue d'analyse                     |
| G   | Label non vérifié                | Aucune imputation                              |

### Méthodes plus avancées : quand les envisager ?

**`SimpleImputer` (constante ou médiane)**

- *Principe :* remplace par une valeur fixe ou la médiane.
- *Condition d'usage :* point de comparaison simple **dans le pipeline d'entraînement**, après séparation temporelle, paramètres calculés sur le train seulement.

**`KNNImputer`**

- *Principe :* s'inspire des voisins les plus proches.
- *Condition d'usage :* après définition de la distance, de l'unité et du régime ; vérifier le gain réel et que les voisins n'utilisent pas le futur.

**`IterativeImputer`**

- *Principe :* estime une variable d'après les autres.
- *Condition d'usage :* plus difficile à expliquer et contrôler : à réserver à une évaluation motivée.

**Exclusion d'un usage Gold**

- *Principe :* la ligne n'entre pas dans un usage donné.
- *Condition d'usage :* si une entrée indispensable manque sans estimation crédible ; expliquer l'effet sur les pannes rares. **Ne jamais effacer la ligne Bronze.**

### Règles générales

- Dans Silver, limiter les règles partagées aux mesures et contextes **validés par le métier**.
- Pour prédire les arrêts non planifiés à **48 h**, chaque variable calculée à l'instant de décision n'utilise que les observations **déjà reçues**.
- Statistiques apprises, mise à l'échelle et choix de modèles appartiennent au **pipeline Gold**, ajusté sur l'entraînement seul.

### 💬 Prompt 6 — préparer une décision, pas remplir tout le tableau

> À partir du registre des absences, propose par cas une méthode candidate, les informations métier à obtenir, les limites temporelles et la possibilité de ne pas imputer. Écris une table des décisions avec `variable`, `usage`, `machine/groupe`, `max_gap`, `méthode`, `version`, `validateur`, `statut`. Simule trois lignes : report causal d'une mesure récente, interpolation exclusivement rétrospective, absence à conserver. Montre côte à côte valeur originale, estimation, indicateur `was_missing`, motif et lien Bronze. Ne modifie pas les tables source et ne produis aucun label de panne.

---

## 8. Ajouter les raccourcis au Makefile et montrer une sortie

Conserver les cibles `migration` et `migrate` de l'atelier Bronze, et ajouter les suivantes. Le notebook appelle les **mêmes fonctions** que les commandes, pour ne pas maintenir deux pipelines concurrents.

```make
.PHONY: silver-check silver-build silver-profile silver-report

silver-check:
	uv run --env-file .env python -m silver.build --check

silver-build:
	uv run --env-file .env python -m silver.build --bronze-batch "$(batch)"

silver-profile:
	uv run --env-file .env python -m silver.profile --silver-run "$(run)"

silver-report:
	uv run --env-file .env python -m silver.report --silver-run "$(run)"
```

### Rôle de chaque cible

| Cible                            | Ce qu'elle fait                       |
| -------------------------------- | ------------------------------------- |
| `make silver-check`              | Contrôle préalable, sans rien écrire  |
| `make silver-build batch=<UUID>` | Construit le Silver à partir d'un lot |
| `make silver-profile run=<UUID>` | Génère graphiques et registres        |
| `make silver-report run=<UUID>`  | Met en forme le bilan                 |

> ⚠️ `make silver-build` **doit refuser** un `batch` absent ou un lot non admissible.

Les modules `silver.build`, `silver.profile` et `silver.report` sont ceux que les prompts précédents font créer. Adapter ces noms si la classe a choisi d'autres modules, mais **garder le même ordre de contrôle**.

### Ordre d'exécution

1. `make silver-check`
2. Revue du modèle et des décisions.
3. `uv run --env-file .env alembic revision -m "create silver"`, puis **écrire à la main** la migration initiale.
4. `make migrate`
5. `make silver-build batch=<UUID>`

**Plus tard :** `make migration m="..."` (autogénération) pour les évolutions — résultat **toujours relu**.

### Exemple de fragment de rapport de diagnostic

Fondé sur le fichier de référence, **avant décision de consolidation**, et sans prétendre qu'un Silver a déjà été exécuté :

```markdown
# Diagnostic Silver — télémétrie, construction <silver_run_id>

| Élément                                        | Valeur                                                                  |
| ---------------------------------------------- | ----------------------------------------------------------------------- |
| Entrée                                         | bronze.telemetry, batch_id=<UUID réel>, checksum_version=json-values-v1 |
| Source analysée                                | datas/telemetry.csv                                                     |
| Enregistrements                                | 135 626                                                                 |
| Couples (machine_id, timestamp) distincts      | 134 280                                                                 |
| Groupes répétés                                | 1 340 (1 334 doubles, 6 triples)                                        |
| Lignes supplémentaires vs une ligne par couple | 1 346                                                                   |
| Copies strictes (valeurs source)               | 0                                                                       |
| Décision de consolidation                      | EN ATTENTE de validation métier                                         |

## Absences dans le fichier source

| Colonne           | Vides |
| ----------------- | ----: |
| temperature_c     |   894 |
| pressure_bar      |   995 |
| rotation_mean_rpm |   958 |

Mesures Silver retenues / conflits / estimations : <à remplir après exécution>
Figures : boxplot_temperature_par_modele.png ; courbe_48h_cas_revu.png
```

> ℹ️ Le nombre `134 280` décrit les **clés candidates** du fichier, pas le volume Silver obligatoire. Si le métier juge que deux lectures à la même heure sont distinctes, les deux peuvent rester dans Silver, et leurs sources doivent rester accessibles. Les registres et le bilan de rapprochement exposent la décision réellement appliquée.

---

## 9. Déroulé court de l'atelier et vérifications

1. **Afficher** les quatre sources Bronze et le `batch_id` choisi ; lire le rapport d'ingestion et relever les incertitudes.
2. **Dessiner** Machine → Télémétrie, puis Incident, Maintenance et les liens de provenance ; argumenter la 3FN.
3. **Écrire** le contrat de transformation ; créer et appliquer la migration Silver ; contrôler les types en base.
4. **Comparer** les checksums et les couples machine–heure ; présenter les groupes répétés au métier avant de choisir une règle.
5. **Tracer** les boxplots par groupe, examiner quelques points sur des courbes de 48 h ; puis isoler manquants et erreurs de conversion.
6. **Remettre** les artefacts du temps A ; discuter les sept cas d'imputation, simuler uniquement les règles validées, préparer la suite Gold.

### Question finale pour les stagiaires

> Deux lignes `MACH-01` à la même heure affichent des températures différentes. **Quelles preuves faudrait-il pour les moyenner ?**

Preuves attendues :

- granularité réelle des mesures ;
- capteur / source de chaque ligne ;
- cadence et horodatage ;
- réémission éventuelle ;
- validation métier de l'agrégation ;
- conservation des deux provenances.

Une moyenne sans ces éléments crée une **nouvelle donnée qui a l'air certaine**.

---

## Références techniques

- **PostgreSQL** — clés et contraintes : [ddl-constraints](https://www.postgresql.org/docs/current/ddl-constraints.html)
- **Alembic** — autogénération et revue des migrations : [autogenerate](https://alembic.sqlalchemy.org/en/latest/autogenerate.html)
- **pandas** — boxplots par groupe : [DataFrame.boxplot](https://pandas.pydata.org/docs/reference/api/pandas.DataFrame.boxplot.html)
- **pandas** — interpolation et limites : [Series.interpolate](https://pandas.pydata.org/docs/reference/api/pandas.Series.interpolate.html)
- **scikit-learn** — valeurs manquantes et indicateurs : [impute](https://scikit-learn.org/stable/modules/impute.html)
- **scikit-learn** — prévenir les fuites train/test : [common pitfalls](https://scikit-learn.org/stable/common_pitfalls.html)
- **Dans ce dossier** — `14_bronze_vers_silver_guide_stagiaires.md` et `20_imputation_cas_metier_Indusense.md` (discussions avec le métier)
