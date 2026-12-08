# Modèle de données

## 1. Règles de modélisation

Elles sont issues du cahier des charges et appliquées sans exception.

| Règle | Application |
|---|---|
| Les identifiants métier ne sont jamais concaténés | `LocationKey(warehouse_id, location_id)` est une clé composite. Aucune colonne « ENTREPOT&EMPLACEMENT » nulle part. |
| Chaque dimension a sa colonne et une clé technique | Toutes les tables mutables portent un `id UUID` en plus de leur clé métier. |
| Article, unité, emplacement, BOM et prix sont snapshotés | Chaque campagne possède sa copie complète des référentiels. |
| Les valeurs calculées conservent la règle et la version de code | `engine_version` sur la campagne et sur chaque exécution de consolidation. |
| La preuve documentaire est référencée **et vérifiable** | `count_sheet.evidence_path` et `import_batch.storage_path` pointent vers le volume UC ; le chemin porte l'empreinte du contenu, et une feuille scannée conserve `evidence_sha256` / `evidence_bytes` / `evidence_mime`. Un volume se modifie depuis l'espace de travail : le chemin dit *où*, l'empreinte dit *lequel*. |
| Un enfant ne peut pas appartenir à la campagne d'un autre | Clés uniques `(id, campaign_id)` sur `count_journal`, `zone` et `count_sheet` ; clés étrangères **composites** depuis `count_journal_line`, `count_sheet`, `count_sheet_line` et `arbitration`. La permission d'écriture se vérifie sur la campagne de l'URL, les identifiants arrivent dans le corps : c'est Postgres qui garantit qu'ils désignent la même campagne. |
| Un chargement porte un seul identifiant de lot | Le stock ERP et l'écart backflush marquent leurs lignes avec l'identifiant que porte aussi leur ligne d'`import_batch`. Deux identifiants pour un chargement rendaient « d'où vient cette quantité » sans réponse. |
| Les suppressions logiques sont préférées aux suppressions physiques | `deleted_at` partout ; le journal d'audit résout donc toujours. Une campagne qui a une histoire ne se supprime plus **physiquement** : `audit_event.campaign_id` est `ON DELETE RESTRICT`, et un trigger `BEFORE TRUNCATE` refuse de vider la trace (migration 020). |
| Un chargement qui remplace n'écrit pas un ensemble amputé | Stock ERP, écart backflush et nomenclature en mode remplacement refusent d'écrire dès qu'une ligne est rejetée : les lignes manquantes deviendraient des lignes supprimées. Dérogation explicite par `allowPartial`, tracée dans le rapport du lot. |
| Un journal ERP n'est pas un emplacement | `count_journal` reste un par (campagne, entrepôt, emplacement) — c'est l'unité de comptage, de progression et de gel. `erp_journal` est un objet **à côté** : il tient à un entrepôt et couvre plusieurs emplacements (48 journaux sur 73 dans l'export du 13 juin 2026, jusqu'à 54). Deux grains, deux tables, et `erp_journal_line` garde celui de l'étiquette quand `count_journal_line` garde celui sur lequel tout le reste est écrit. |
| Le périmètre d'un journal se déclare, il ne se devine pas | Les emplacements de ses lignes ne suffisent pas : certaines ne portent un autre emplacement que pour matérialiser un déplacement (1 932 lignes sur 58 345). `erp_journal_scope` porte la déclaration humaine, et un index unique `(campagne, entrepôt, emplacement)` garantit qu'un emplacement n'appartient qu'à un journal. |
| Un identifiant se transporte, il ne se normalise pas | `label_id` et `serial_number` sont en `TEXT`, sans majuscules ni espaces recollés : « 001609231 » perd trois caractères au premier passage par un entier, et une étiquette tronquée ne se rattache plus à rien. Les clés métier, elles, restent normalisées. |
| La référence porte sa date | `book_stock.reference_date`. Une campagne qui précompte a une référence composite : le jour J pour la plupart des emplacements, la date du précomptage pour les emplacements scellés. C'est la règle générale — la référence est *ce contre quoi la campagne a été comptée* — appliquée à deux dates. |
| Une référence absente n'est pas une référence nulle | `count_journal_line.qty_on_hand` vaut `NULL` quand aucune référence ERP n'est connue (saisie manuelle, ligne née d'un scan) et `0` quand l'ERP annonce zéro. Les confondre ferait d'un article que l'ERP ignore un écart franc. |
| L'archive porte l'identifiant, jamais le code | Les tables Delta sont partitionnées par `campaign_id` : un code métier se réutilise après une suppression logique, et deux campagnes homonymes écrasaient leurs archives. La table `publication`, écrite en dernier, dit qu'un dossier est complet ; `campaign.published_at` le rapporte à Lakebase, où la clôture le consulte. |

## 2. Types numériques

```sql
qty       NUMERIC(20,6)   -- 6 décimales : grammes, mètres, ratios BOM (4,86 KG)
money     NUMERIC(20,2)   -- 2 décimales, arrondi half-up (convention comptable)
ratio     NUMERIC(10,6)   -- tolérances et pourcentages
```

Aucun flottant binaire dans le domaine. `0.1 + 0.2 ≠ 0.3` en binaire, et un
total qui ne correspond pas à la somme des lignes affichées à côté est
exactement le symptôme qui a fait perdre confiance dans le classeur Excel.

L'arrondi n'a lieu qu'aux frontières : persistance et affichage. L'arithmétique
intermédiaire ne perd jamais de précision.

## 3. Schéma opérationnel (Lakebase / PostgreSQL)

```
campaign ─┬─ threshold                    (seuils par type d'article)
          │
          ├─ item                         (référentiel articles figé)
          ├─ bom_link                     (nomenclatures figées)
          ├─ warehouse
          ├─ location                     PK (campaign, warehouse, location)
          │
          ├─ book_stock                   (snapshot ERP figé du jour J — la
          │                                référence *unique* de la campagne,
          │                                pour tout emplacement, précompté
          │                                ou non)
          │
          ├─ erp_journal ──┬─ erp_journal_scope   (le périmètre déclaré = scellé)
          │    le journal    └─ erp_journal_line    (la ligne brute, par étiquette)
          │    tel que l'ERP le tient : un entrepôt, plusieurs emplacements.
          │    C'est *lui* le précomptage : il porte la date de comptage et le
          │    scellement, et il n'y a pas d'objet « lot » entre les deux.
          │
          ├─ early_count_drift            (ERP@J − compté@T0 : ce qui a bougé
          │                                entre le précomptage et le jour J.
          │                                Un indice en affichage seul, sans
          │                                action requise ni blocage.)
          │
          ├─ count_journal ──── count_journal_line
          │    1 par emplacement actif      qty_imported / qty_manual séparées
          │
          ├─ zone ──── count_sheet ──── count_sheet_line
          │    └─ closed_at / closed_by   (« zone terminée » : la seule donnée
          │                                d'état du parcours de comptage. Les
          │                                deux autres statuts d'une zone se
          │                                déduisent de ses quantités. La feuille,
          │                                elle, n'a plus d'état)
          │  passes 1|2   (1 par passage)      section : LINE_SIDE / WIP / WIP_OK
          │  free_entry
          │  manager_code
          │        └─ arbitration           (comparaison n°1 vs n°2)
          │
          ├─ manager                      (5 postes, avec l'identité de chacun)
          ├─ warehouse_manager            (entrepôt → gestionnaire, clé AUTRES)
          ├─ item_portfolio               (article → personne qui le suit)
          ├─ item_product                 (article → produit fabriqué)
          │
          ├─ consolidation_run ─┬─ consolidation_line   (journal GENERIQUE produit)
          │                     └─ wip_breakdown        (traçabilité de l'éclatement)
          │
          ├─ adjustment_line              (mouvements post-comptage)
          ├─ variance_analysis            (cause humaine + proposition IA, séparées)
          │    └─ variance_cause          (jusqu'à 3 causes par écart : rang, commentaire, part)
          │
          ├─ campaign_backflush           (écart backflush figé sur une période)
          │
          ├─ stock_flow_run ─┬─ stock_flow_input   (1 par flux chargé : provenance
          │  comparaison     │                      ERP / fichier / saisie)
          │  avec une        └─ stock_flow_erp     (production et conso. théorique)
          │  campagne antérieure
          │
          ├─ import_batch                 (provenance de chaque chargement)
          └─ audit_event                  (append-only, UPDATE/DELETE neutralisés)

          └─ scan_job                    (lecture d'un scan : statut, avancement,
                                            rapport, chronomètres. `sheet_id`
                                            renseigné = une feuille ; nul = une
                                            pile multi-feuilles)

assignable_cause                          (référentiel de site, hors campagne)
schema_migration                          (bookkeeping des migrations)

erp_base_article, erp_bom,                (miroirs Lakebase des tables Unity
erp_ecart_backflush, erp_mouvements,       Catalog, alimentés par un job — voir
erp_stock_snapshot                         le guide de déploiement)
```

### 3.1 Pourquoi `qty_imported` et `qty_manual` sont deux colonnes

```sql
qty_imported NUMERIC(20,6),   -- ce que l'ERP a envoyé
qty_manual   NUMERIC(20,6),   -- ce qu'un humain a décidé
CHECK (qty_imported IS NOT NULL OR qty_manual IS NOT NULL)
-- quantité retenue = COALESCE(qty_manual, qty_imported)
```

C'est ce qui permet de recharger l'export ERP autant de fois qu'on veut pendant
la journée sans jamais détruire une correction. Une colonne unique obligerait à
choisir entre « je perds les corrections » et « je ne rafraîchis plus ».

**Le rechargement rapproche sur (journal, article)** — migration 032. Il ne le
faisait pas : il supprimait les lignes sans valeur manuelle, puis réinsérait
toutes celles du fichier avec un identifiant neuf, sans jamais retrouver celle
qui portait déjà l'article. La ligne corrigée à la main survivait au ménage
— c'est ce qui la protège, et c'est juste — et l'import lui en ajoutait une
seconde à côté. Les deux vivaient, et la somme les additionnait. Le journal
GENERIQUE, rempli par la consolidation avec des valeurs *manuelles*, y était
exposé en entier : sur une campagne terrain, ses 245 articles ont été comptés
deux fois après son retour de l'ERP.

**Aucun index unique ne porte (journal, article)**, et c'est délibéré : l'écran
permet d'ajouter deux lignes pour un même article — deux relevés distincts au
même endroit, qui s'additionnent légitimement. Ce qui ne doit pas coexister,
c'est une ligne *importée* à côté d'une ligne qui porte déjà une valeur : les
deux décrivent la même mesure. Quand plusieurs lignes manuelles existent, l'écho
de l'ERP se pose sur une seule d'entre elles, choisie par son identifiant — un
tri par `updated_at` se déplacerait à chaque rechargement, puisque le
rechargement met justement cette colonne à jour.

### 3.2 Pourquoi le nombre de comptages appartient à la zone

```sql
ALTER TABLE zone ADD COLUMN passes SMALLINT NOT NULL DEFAULT 2
    CHECK (passes IN (1, 2));
```

Porté par la campagne, il obligeait à compter deux fois **toutes** les zones ou
aucune. Une salle de métrologie à trois références n'a pas besoin du dispositif
d'un bord de ligne, et lui imposer un second comptage produisait surtout des
feuilles vierges. Le défaut reste 2 : le double comptage est la règle, le
comptage unique l'exception qu'on assume, zone par zone.

Conséquences en cascade, toutes portées par la même colonne :

* `resolve_zone_quantities` n'émet plus l'avertissement « un seul passage » pour
  une zone qui n'en attendait qu'un — il n'a de sens que lorsque deux étaient
  attendus ;
* une zone à un passage ne produit aucune ligne d'arbitrage : il n'y a pas de
  second avis à comparer, et en fabriquer un bloquerait la consolidation pour
  une décision que personne ne peut prendre ;
* ramener une zone à 1 supprime la feuille n°2, donc l'opération est **refusée**
  — en nommant les zones — si cette feuille porte déjà une quantité saisie.
  Repasser à 2 recrée la feuille *et* sa liste d'articles : la recréer vide
  rendrait le second comptage aveugle.

### 3.3 `free_entry` : une feuille vide voulue n'est pas une feuille oubliée

Les deux se ressemblent exactement en base — une feuille sans ligne. Sans le
drapeau, le contrôle de préparation `ZONE_WITHOUT_LINES` signalait les deux, et
un avertissement qui se déclenche à tort finit par ne plus être lu.

### 3.4 Gestionnaires et périmètres

```sql
manager           (campaign_id, code) + actor   -- l'identité transmise par le proxy
warehouse_manager (campaign_id, warehouse_id) → manager_code
zone.manager_code
```

`actor` est ce qui permet au serveur de résoudre « mon périmètre » sans que le
client ne nomme jamais un gestionnaire — c'est ce qui rend le filtrage
opposable. `warehouse_manager.warehouse_id` accepte la valeur réservée
**`AUTRES`** : elle rattache d'un coup tout entrepôt sans affectation explicite,
sinon un entrepôt découvert par un nouvel import de stock ERP tomberait hors
de tout périmètre sans que personne ne le voie. Aucune clé étrangère vers
`warehouse` : le référentiel des entrepôts naît du stock ERP, chargé *après*
la préparation.

Le périmètre est un **filtre, jamais une permission** : aucune écriture n'en
dépend, et la matrice de gel reste la seule autorité sur ce qui est modifiable.

### 3.5 Portefeuilles : la seconde découpe, sur les articles

```sql
item_portfolio (campaign_id, item_number, actor)    -- la même identité
```

Deux découpes cohabitent parce qu'elles répondent à deux questions. Le
**périmètre** d'un gestionnaire porte sur des *emplacements* : quels journaux,
quelles zones sont à lui. Le **portefeuille** porte sur des *articles* : un
acheteur suit ses références partout où elles sont, quel que soit l'entrepôt
qui les range, et le périmètre ne l'aide en rien. Elles se cumulent sans se
connaître — on peut suivre des références dans un entrepôt qu'on ne pilote pas.

**Plusieurs propriétaires par référence**, l'identité faisant partie de la clé
(migration 034). La 033 l'avait mise en colonne — un propriétaire et un seul,
sans ambiguïté — et cette forme décrivait mal l'organisation : un acheteur et un
contrôleur de gestion suivent les mêmes articles, aucun n'étant le propriétaire
de l'autre.

Trois décomptes en découlent, et ils ne comptent pas la même chose :

| Question | Compte |
|---|---|
| Combien X en suit-il ? | des **lignes** — la somme dépasse le nombre de références dès qu'une est partagée, et c'est exact |
| Combien de références sont couvertes ? | des `item_number` **distincts** |
| Combien sont orphelines ? | référentiel moins les précédentes |

Prendre la hauteur de la table pour le deuxième ferait passer une référence
suivie à deux pour deux références couvertes, et l'écran annoncerait moins
d'orphelines qu'il n'y en a — l'erreur qui rassure au lieu d'alerter.

`actor` n'est pas une clé étrangère vers `manager`, et délibérément : une
référence peut être suivie par quelqu'un qui ne pilote aucun emplacement — un
acheteur, un contrôleur de gestion — et lier les deux obligerait à inventer un
poste de gestionnaire pour lui donner des articles.

Table à part plutôt que colonne sur `item` : le référentiel articles **gèle à
l'entrée en comptage**, alors que la répartition du travail bouge — quelqu'un
tombe malade le matin du jour J, l'analyse se répartit autrement trois semaines
plus tard. Le portefeuille suit donc la garde `managers`, ouverte jusqu'à la
clôture.

Comme le périmètre, c'est un **filtre et jamais une permission** : la bascule
« Mes références » du stock ERP, de l'écart backflush et des écarts n'interdit
rien, elle cache.

Le chargement a **deux portées**. Entre les références, il fusionne : un fichier
de trente références ne dit rien des quatre cent cinquante autres. Sur une
référence qu'il cite, il remplace : ses lignes sont la liste complète de ceux qui
la suivent. C'est ce qui permet de retirer *une* personne d'une référence
partagée — on recharge la référence avec la liste voulue — là où une fusion pure
ne saurait qu'ajouter et obligerait à tout vider pour enlever quelqu'un. Une
adresse vide est le cas limite de cette règle : une référence citée sans personne
n'est à personne.

### 3.6 Produits fabriqués : la découpe qui rapproche

```sql
item_product (campaign_id, item_number) + product
```

Une troisième découpe, et elle ne répartit rien. Le **périmètre** répartit des
emplacements entre gestionnaires ; le **portefeuille** répartit des articles
entre personnes ; celle-ci dit ce que l'usine fait de la référence, et elle sert
à *rapprocher*.

Ce qu'elle fait voir et que rien d'autre ne montre : deux références du même
produit dont les écarts se compensent à peu près ne sont pas deux anomalies
indépendantes. C'est la signature d'une **inversion au comptage** — un plus ici,
un moins là, sur deux pièces qui se ressemblent et voisinent sur le même
assemblage. Ni la catégorie, ni le programme, ni l'emplacement ne rapprochent ces
deux lignes : l'emplacement les sépare même aussi mal que la référence, puisque
les deux pièces sont justement au même endroit.

`Programme` existe déjà et répond à une autre question : pour quel marché la
pièce est produite, pas de quel assemblage elle fait partie. Les deux colonnes
sont côte à côte dans l'export Excel, ce qui est la façon la plus courte de
rendre leur différence lisible.

Le rapprochement lui-même est un calcul, pas une intuition :
`inventory.domain.inversion` le pose sur des quantités, sans base et sans modèle.
Deux conditions — au moins deux références, et un solde faible devant ce qui a
bougé. C'est un **indice** : deux écarts qui se compensent peuvent être deux
erreurs indépendantes tombant du bon côté, et rien n'est corrigé automatiquement.

Une référence appartient à **un** produit : la clé le dit, et la recharger la
déplace. Là où le portefeuille a dû s'élargir — plusieurs personnes suivent
légitimement la même référence — ce rattachement-ci n'a pas de raison de le
faire, et une clé large ferait compter deux fois le même écart dans deux
produits.

Table à part, et pour la même raison que les portefeuilles : sa place est une
colonne du référentiel articles, et c'est là qu'elle ira. Mais `item` **gèle à
l'entrée en comptage**, donc sur les campagnes déjà gelées — celles précisément
qu'on analyse — une colonne d'`item` serait arrivée trop tard pour servir.

### 3.7 Pourquoi l'audit est protégé au niveau du moteur

```sql
CREATE OR REPLACE RULE audit_event_no_update AS ON UPDATE TO audit_event DO INSTEAD NOTHING;
CREATE OR REPLACE RULE audit_event_no_delete AS ON DELETE TO audit_event DO INSTEAD NOTHING;
```

Une convention de code se contourne par accident. Une règle SQL, non : même un
bug dans la couche service ne peut pas réécrire l'histoire.

### 3.8 Concurrence

Toutes les tables mutables portent `row_version BIGINT`. Les écritures qui
peuvent entrer en conflit (correction d'une ligne de comptage) comparent la
version attendue et renvoient un **409** plutôt qu'un dernier-arrivé-gagne
silencieux. Le jour J, dix personnes travaillent en parallèle : c'est le moment
où ça compte.

### 3.9 Index

Ils suivent les chemins réellement empruntés :

| Index | Requête servie |
|---|---|
| `count_journal_uq (campaign, warehouse, location)` | Un journal par emplacement — garantie d'unicité, pas seulement performance |
| `cjl_journal_idx (journal_id) WHERE deleted_at IS NULL` | Ouverture d'un journal |
| `book_stock_uq (campaign, item, warehouse, location)` | Réconciliation |
| `item_name_idx (campaign, lower(name) text_pattern_ops)` | Recherche par désignation |
| `audit_campaign_idx (campaign, at DESC)` | Journal d'audit paginé |
| `erp_journal_line_uq (journal, site, entrepôt, emplacement, étiquette, article)` | Ce qui identifie une ligne ERP — voir ci-dessous |

Les index partiels (`WHERE deleted_at IS NULL`) évitent d'indexer les lignes
logiquement supprimées, qui ne sont jamais lues.

**`erp_journal_line_uq` porte les coordonnées, pas le numéro de ligne.** Il a
porté « journal + numéro de ligne » jusqu'à la migration 031. Quatre extractions
réelles du même jour ont montré que ce numéro n'est pas celui de l'ERP : la
chaîne d'extraction l'invente pour départager des lignes que l'ERP numérote
pareil — un journal par étiquette y descend « 1, -1, -2, … -79 », un autre porte
un « 13,5 ». Il dépend donc de l'ordre des lignes : une étiquette saisie entre
deux extractions décale tout ce qui suit, et la même palette change de clé d'un
quart d'heure à l'autre. Comme clé d'unicité il manquait des deux côtés — trop
strict, « 13,5 » faisait refuser la ligne entière ; trop lâche, la colonne était
nullable et Postgres tient deux NULL pour distincts. La colonne a été supprimée
plutôt que laissée vide ; l'export la contient toujours, et l'écran d'import
l'annonce parmi les colonnes non utilisées.

### 3.1 Les clés composites, et pourquoi elles existent

La garde d'écriture vérifie une permission sur la campagne de l'**URL**. Les
identifiants des objets, eux, arrivent dans le **corps** de la requête. Rien
dans cette architecture ne relie les deux : un gestionnaire habilité sur la
campagne A pouvait poster un journal, fermer une zone ou supprimer une ligne de
la campagne B en connaissant son identifiant, et la garde n'y voyait rien
puisqu'elle avait bien vu A.

Le correctif est en deux couches, et les deux sont nécessaires.

**Applicative** — chaque écriture est portée par sa campagne :
`WHERE campaign_id = ? AND id = ?`. Neuf méthodes de dépôt exigent désormais
`campaign_id` en premier paramètre, sans valeur par défaut.

**Structurelle** — migration 018. `count_journal`, `zone` et `count_sheet`
portent une clé unique `(id, campaign_id)`, redondante avec leur clé primaire ;
c'est le prix d'une garantie qui reste vraie même si une requête future oublie
le filtre. Les clés étrangères simples de `count_journal_line`, `count_sheet`,
`count_sheet_line` et `arbitration` sont **remplacées** — pas doublées — par
des clés composites. Garder les deux laisserait croire que la garantie tient
alors que seule la plus faible s'appliquerait.

## 4. Schéma analytique (Delta / Unity Catalog)

Alimenté par `jobs/publish_campaign_to_delta.py`, partitionné par
`campaign_code`, écrit en `replaceWhere` pour être idempotent.

| Table | Contenu |
|---|---|
| `campaign` | Cycle de vie et horodatages de gel |
| `item_snapshot`, `bom_snapshot` | Référentiels de la campagne |
| `book_stock_snapshot` | Photographie ERP, valorisée |
| `count_result` | Comptages retenus, importé et manuel côte à côte |
| `wip_breakdown` | Traçabilité de l'éclatement du WIP |
| `adjustment` | Mouvements post-comptage |
| `variance_analysis` | Cause humaine **nommée** (la principale) + proposition IA nommée |
| `variance_cause` | **Toutes** les causes d'un écart — une ligne par cause, trois au plus : rang, libellé, commentaire, part en % |
| `assignable_cause` | Référentiel de site des causes — hors campagne, réécrit à chaque publication |
| `audit_event` | Journal d'audit archivé |

#### La cause publiée porte son libellé

`variance_analysis` ne publiait que `cause_code` — « 1 », « 11 », « 99 » — et le
référentiel qui les traduit ne vivait que dans Lakebase. Un lecteur du catalogue
voyait donc des causes qu'il lui était impossible de nommer, et une synthèse
disait « cause 11 » là où il fallait lire « écart consommation (backflush) ». Une
archive qui ne se comprend pas sans la base opérationnelle qu'elle est censée
survivre n'est pas une archive.

Le libellé est donc **recopié** sur la ligne (`cause_label`, `cause_family`, et
`ai_suggested_cause_label` pour la proposition du modèle), résolu au moment de la
publication. C'est une dénormalisation voulue : le référentiel est de site, il
n'est pas gelé avec la campagne, et reformuler la cause 7 l'an prochain
changerait rétroactivement ce que dit un dossier clos — or un dossier clos est
précisément ce qui ne doit plus bouger.

`assignable_cause` publie à côté le vocabulaire **courant**, avec la description
longue et l'ordre d'affichage. Les deux ne disent pas la même chose et aucun ne
remplace l'autre : la ligne porte le libellé de l'époque, la table celui
d'aujourd'hui. Et c'est la table, seule, qui permet de répondre à « quelles
causes le site reconnaît-il, et lesquelles n'ont jamais servi ».

Ces trois colonnes ont été ajoutées après coup. `CREATE TABLE IF NOT EXISTS` ne
touche pas une table déjà déployée, donc le fichier porte aussi trois
`ALTER TABLE … ADD COLUMNS` — que `scripts/apply_unity_catalog.py` rejoue sans
erreur, `ADD COLUMNS` n'admettant pas d'`IF NOT EXISTS` dans Databricks SQL.
Sans eux, un catalogue existant aurait gardé l'ancienne forme et la publication y
aurait écrit des libellés absents sans rien signaler : le job aligne sur le
schéma de la table et comble par NULL ce qu'elle n'a pas.

#### Plusieurs causes par écart

Un écart porte jusqu'à **trois** causes, chacune avec son commentaire et, quand
on a su la chiffrer, sa part. Elles sont dans `variance_cause`, une ligne par
cause : `position` (1 = principale), `cause_code`, `cause_label`, `cause_family`,
`comment`, `share_pct`.

`variance_analysis` n'a pas bougé : elle garde la cause **principale** dans ses
colonnes de toujours et reste à une ligne par (campagne, article). C'est ce qui
laisse `v_variance` telle quelle — y déplier les causes aurait démultiplié chaque
écart qui en porte plusieurs, et faussé toutes les sommes faites sur la vue.
« Quelle valeur d'écart la cause 7 explique-t-elle » se lit donc en joignant
`v_variance` à `variance_cause` sur `(campaign_id, item_number)` et en pondérant
par la part.

`share_pct` est **vide** quand la part n'a pas été chiffrée. L'écran, pour sa
répartition, partage alors à parts égales ce que les causes chiffrées laissent ;
l'archive, elle, garde ce qui a été **saisi**, pas ce qui en a été déduit.

La table est nouvelle : un catalogue déjà déployé la reçoit en rejouant
`scripts/apply_unity_catalog.py`. Tant que ce n'est pas fait, la publication
s'arrête **avant d'écrire quoi que ce soit**, en nommant la table manquante.

### Vues

| Vue | Usage |
|---|---|
| `v_variance` | Écarts réconciliés par article, **avec la cause et son libellé** — la base de tout le reste |
| `v_campaign_kpi` | Indicateurs de campagne, trois fiabilités distinctes |
| `v_variance_recurrence` | Récurrence inter-campagnes : fuite structurelle vs accident |
| `v_wip_contribution` | Où le WIP envoie de la valeur |

`v_variance` est le point d'entrée naturel de toute synthèse de campagne, et la
cause n'y figurait pas du tout : la vue joignait le stock, le comptage, les
ajustements et le référentiel articles, jamais l'analyse. Demander « quelle est la
principale cause d'écart de cette campagne » obligeait donc à connaître une table
que la vue ne nomme pas — ce qu'un lecteur génératif, interrogeant le catalogue en
langage naturel, ne devine pas. Elle porte maintenant `cause_code`, `cause_label`,
`cause_family`, `cause_comment`, `cause_accepted` et les deux colonnes de la
proposition IA. La jointure ne démultiplie rien : `variance_analysis` a une ligne
par (campagne, article), garantie par un index unique côté Lakebase.

## 5. Les indicateurs, et pourquoi ils sont trois

C'est le point le plus important du modèle, et celui que le classeur legacy
confondait.

### Fiabilité nette

```
1 − |Σ écart €| / Σ stock ERP €
```

Les excédents compensent les manques. Répond à **« avons-nous gagné ou perdu de
la valeur ? »**. C'est la mesure comptable — et la plus flatteuse.

### Fiabilité brute

```
1 − Σ |écart €| / Σ stock ERP €
```

Chaque erreur compte, dans les deux sens. Répond à **« de combien nous
sommes-nous trompés ? »**.

> Un écart de +100 k€ et un de −100 k€ ne font pas zéro erreur : ils font deux
> erreurs. **C'est l'indicateur à piloter.**

### IRA — Inventory Record Accuracy

```
nombre de couples article/emplacement dans la tolérance / nombre total
```

Standard WMS. Ignore complètement les montants : un écart de 3 pièces sur une
vis compte autant qu'un écart de 3 stators. Répond à **« quelle part de nos
enregistrements était juste ? »** — c'est la mesure de la qualité du *processus*,
pas de son impact financier.

Les trois sont affichées **côte à côte** dans l'application, avec leur définition
en infobulle. Publier l'une sans les autres, c'est choisir sa conclusion avant
de calculer.

### Matérialité

Un écart est *matériel* quand il franchit **toutes** les barrières de son type :

```
|Δ€| ≥ valeur_absolue  ET  |Δqté| ≥ plancher  ET  |Δqté|/qté_livre ≥ ratio
```

La conjonction — et non la disjonction — garde la liste d'exceptions à une
taille exploitable. Une seule exception à cette règle : `qté_livre = 0` rend la
ligne toujours matérielle, parce que du stock inconnu du système n'est jamais
une différence d'arrondi.

## 6. Cycle de vie et gel

Voir la matrice complète dans [`02-architecture.md`](02-architecture.md#la-matrice-de-gel).
La source de vérité est `inventory.domain.workflow.mutability_of()`, utilisée
**à la fois** par le serveur (qui refuse) et par l'interface (qui désactive).

## 7. Vocabulaire

| Terme legacy | Terme actuel | Signification |
|---|---|---|
| `BDL` | Bord de ligne (`LINE_SIDE`) | Composant compté tel quel |
| `MOM waiting`, `Éclaté` | WIP (`WIP`) | En-cours non déclaré → éclaté en nomenclature |
| `MOM OK` | WIP assemblé (`WIP_OK`) | Ensemble déclaré dans l'ERP → compté tel quel |
| `INVE` | (inchangé) | Inventaire par étiquette, généré par scan |
| `INVV` | (inchangé) | Inventaire vrac, saisi ou consolidé |

Les anciens libellés sont reconnus **uniquement à l'import**
(`legacy_section_alias`), pour permettre de reprendre un ancien classeur.
L'interface, les exports et la base ne parlent que le vocabulaire actuel.
