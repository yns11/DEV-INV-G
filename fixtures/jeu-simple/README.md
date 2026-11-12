# Jeu de données simple — une campagne pour apprendre

Une petite campagne complète, faite pour **découvrir l'application, la montrer ou
former quelqu'un** : onze articles, deux entrepôts, trois journaux de comptage et
deux journaux d'ajustement. Tout s'importe tel quel depuis les écrans, dans
l'ordre des fichiers.

Le [jeu de données de contrôle](../jeu-de-donnees/README.md) sert, lui, à
vérifier chaque règle du produit. Celui-ci en retire délibérément tout ce qui
complique la première prise en main :

| Absent de ce jeu | Pourquoi |
|---|---|
| Comptages avancés (précomptages scellés) | Un concept à part, qui se découvre une fois le reste compris |
| Exclusions, hors périmètre | Aucun article n'est écarté : tout ce qui est chargé compte |
| Nomenclatures et WIP à éclater | Pas de consolidation GENERIQUE, donc pas de feuilles ni d'arbitrage |
| Emplacement `B06VRAC / GENERIQUE` | Remplacé par des emplacements ordinaires |
| Prix nul | Chaque article a un prix standard, donc une valeur |

---

## Ce que contient la campagne

- **Code** : `INV-DEMO-01` — **date de comptage** : 4 décembre 2026.
- **11 articles** (`S-101` à `S-111`) : composants, un emballage, un semi-fini, un
  produit fini. Prix standards de 1,50 € à 900 €.
- **2 entrepôts, 5 emplacements** : le magasin `MAG` (`A01`, `A02`, `B01`) et
  l'atelier `ATL` (`L01`, `L02`, bords de ligne).
- **3 journaux de comptage** du jour J, en vrac (INVV), tous postés :
  `CPT-MAG-01` (A01 et A02), `CPT-MAG-02` (B01), `CPT-ATL-01` (L01 et L02).
- **2 journaux d'ajustement**, postés après le comptage : `AJU-01` (un
  recomptage) et `AJU-02` (un ajustement de stock).

Les emplacements n'ont pas de fichier : l'application les crée à partir du stock
ERP et des journaux.

---

## Importer, dans l'ordre

Chaque fichier se dépose de la même façon : bouton **Charger un fichier**, puis
l'écran **Vérification avant import** montre les lignes reçues, acceptées et
rejetées — rien n'est encore enregistré — et **Confirmer l'import** les
enregistre. Le séparateur est le point-virgule, les décimales s'écrivent avec
une virgule.

| # | Fichier | Où le déposer | Phase |
|---|---|---|---|
| 0 | — | **Toutes les campagnes → Nouvelle campagne** : code `INV-DEMO-01`, date du 04/12/2026 | — |
| 1 | `01-articles.csv` | **Articles** | Préparation |
| — | — | Bouton **Passer en comptage**, puis **Confirmer** | |
| 2 | `02-stock-erp.csv` | **Stock ERP**, puis bouton **Geler le stock ERP** | Comptage |
| 3 | `03a-journal-CPT-MAG-01.csv` | **Journaux de comptage**, onglet **Import ERP** | Comptage |
| 4 | `03b-journal-CPT-MAG-02.csv` | idem | Comptage |
| 5 | `03c-journal-CPT-ATL-01.csv` | idem | Comptage |
| — | — | Bouton **Passer en analyse & ajustements**, puis **Confirmer** | |
| 6 | `04a-ajustements-AJU-01.csv` | **Ajustements** | Analyse |
| 7 | `04b-ajustements-AJU-02.csv` | idem | Analyse |

Ce parcours a été déroulé tel quel dans l'interface pour réaliser les captures
du [guide rapide](../../docs/guide-rapide/guide-rapide.md).

L'ordre n'est pas une convention, c'est la règle des phases : le référentiel
articles se fige à l'entrée en comptage, le stock ERP se charge et se gèle au
comptage, et les ajustements n'existent qu'une fois le comptage clos. Importer
un journal à la fois permet de voir l'avancement monter dans l'écran.

Les seuils de matérialité sont **ceux par défaut** d'une nouvelle campagne :
aucun réglage n'est nécessaire pour retrouver les chiffres ci-dessous.

---

## Les situations, article par article

Écart = (compté + ajustements) − stock ERP, valorisé au prix standard.

| Article | Désignation | Emplacement(s) | Situation | Stock ERP | Compté | Ajusté | Écart qté | Écart € | Matériel |
|---|---|---|---|---:|---:|---:|---:|---:|:---:|
| S-101 | Aimant néodyme | MAG/A01 | Compté juste | 400 | 400 | 0 | 0 | 0,00 | non |
| S-102 | Tôle statorique | MAG/A01 | Petit manque, sous les seuils | 1 200 | 1 180 | 0 | −20 | −80,00 | non |
| S-103 | Fil de cuivre émaillé | MAG/A02 | Compté juste (en kilos) | 150 | 150 | 0 | 0 | 0,00 | non |
| S-104 | Roulement 6205 | MAG/A02 | Manque **entièrement corrigé** par le recomptage `AJU-01` | 80 | 60 | 20 | 0 | 0,00 | non |
| S-105 | Arbre moteur | MAG/B01 | Manque au-delà des seuils | 60 | 35 | 0 | −25 | −1 125,00 | oui |
| S-106 | Carter aluminium | MAG/B01 | Compté juste | 30 | 30 | 0 | 0 | 0,00 | non |
| S-107 | Connecteur haute tension | MAG/A01 et ATL/L01 | **Transfert** : −10 au magasin, +10 en bord de ligne | 50 | 50 | 0 | 0 | 0,00 | non |
| S-108 | Carton d'emballage | ATL/L02 | Petit excédent | 500 | 520 | 0 | 20 | 30,00 | non |
| S-109 | Stator bobiné | ATL/L01 | Manque **en partie corrigé** par l'ajustement `AJU-02` | 12 | 8 | 2 | −2 | −500,00 | non |
| S-110 | Moteur complet | ATL/L02 | Pièces introuvables : rien compté | 3 | 0 | 0 | −3 | −2 700,00 | oui |
| S-111 | Capteur de position | ATL/L02 | Compté **sans stock ERP** | 0 | 4 | 0 | 4 | 140,00 | oui |

Quelques lectures qui valent pour toute campagne :

- **S-107 n'a pas d'écart à l'article**, et c'est juste : dix connecteurs ont
  changé d'emplacement sans que l'ERP le sache. La vue *par emplacement* et la
  carte *Transferts* le montrent (440 € déplacés) ; la vue *par article*, qui est
  celle de l'impact financier, n'en montre rien.
- **S-104 et S-109** montrent ce que fait un ajustement : il s'ajoute au comptage
  pour donner le stock physique. Avant ajustements, l'écart compté était de
  −5 035 € ; les deux journaux en expliquent 800 €.
- **S-111 est matériel malgré ses 140 €** : du stock que l'ERP ne connaît pas
  n'est jamais une différence d'arrondi.
- **S-102 et S-109 ne sont pas matériels** : ils restent sous les seuils de leur
  type (1 000 € pour un composant, 2 000 € pour un semi-fini).

---

## Les chiffres attendus

| Mesure | Valeur |
|---|---|
| Stock ERP | **25 000,00 €** pour 2 485 unités |
| Stock physique (compté + ajustements) | **20 765,00 €** pour 2 459 unités |
| Écart net | **−4 235,00 €** pour −26 unités |
| Écart brut | **4 575,00 €** pour 74 unités |
| Écart compté, avant ajustements | −5 035,00 € |
| Ajustements | +800,00 € |
| Fiabilité nette | **83,06 %** |
| Fiabilité brute | **81,70 %** |
| IRA (articles justes) | **5 / 11**, soit 45,45 % |
| Lignes matérielles | **3** (S-105, S-110, S-111) |
| Comptés seuls / ERP seuls | 1 (S-111) / 0 |

Les mêmes chiffres sont dans [`attendu.json`](attendu.json).
`tests/test_jeu_simple.py` charge ces fichiers par les vrais importeurs, déroule
les changements de phase, et vérifie que l'application rend ces chiffres **et**
que ce README les cite à l'identique.

---

## Pour aller plus loin avec ce jeu

Une fois la campagne chargée, quelques gestes à essayer :

1. **Écarts** : cocher S-105 et S-110, puis **Affecter une cause** au lot.
2. **Analyses et causes → Causes** : écrire un commentaire directement dans la
   grille ; regarder la part de l'écart restée sans cause baisser.
3. **Écarts → Exporter** en Excel, puis en PDF : le PDF ne garde que les lignes
   en écart.
4. **Expliquer cet écart** sur S-110 (bouton IA de la ligne), si un modèle est
   configuré.
