# Guide rapide — Campagnes Inventaire

L'essentiel pour mener une campagne d'inventaire de bout en bout, écran par
écran. Le détail de chaque règle est dans le
[guide d'utilisation complet](../04-guide-utilisateur.md) ; ici, seulement ce
qu'il faut savoir pour avancer.

Toutes les captures ont été prises sur le [jeu de données
simple](../../fixtures/jeu-simple/README.md), que vous pouvez importer pour
refaire exactement le même parcours.

---

## L'idée en une phrase

Une campagne est un **dossier qui se fige par étapes** : les articles, puis le
stock ERP, puis les comptages. Chaque étape figée rend les écarts
recalculables à l'identique, aujourd'hui comme dans six mois.

| Phase | Ce qu'on y fait | Ce qui se fige en sortant |
|---|---|---|
| **Préparation** | Charger les articles, régler les seuils | Articles, nomenclatures, seuils |
| **Comptage** | Charger et geler le stock ERP, importer les journaux de comptage | Journaux de comptage |
| **Analyse & ajustements** | Lire les écarts, poser les ajustements, affecter les causes | — |
| **Clôturée** | Consulter, exporter | Tout |

Les causes et leurs commentaires peuvent être saisis **dès le comptage** : on
commente un écart au moment où on l'a sous les yeux.

---

## 1. Créer la campagne

**Toutes les campagnes → Nouvelle campagne.** Un code (il identifie la
campagne partout), un libellé, et la **date de comptage** : le jour J.

![Nouvelle campagne](captures/01-nouvelle-campagne.png)

La campagne s'ouvre en **Préparation**, sur l'écran Articles. Elle apparaît
ensuite dans la liste des campagnes, d'où l'on peut l'ouvrir, la dupliquer
pour la campagne suivante ou la supprimer.

![La liste des campagnes](captures/00-campagnes.png)

---

## 2. Importer un fichier — le même geste partout

Articles, stock ERP, journaux, ajustements : tous les imports fonctionnent de
la même façon.

1. **Charger un fichier** (Excel ou CSV au format de l'export ERP).
2. L'écran **Vérification avant import** montre ce qui a été lu : lignes
   reçues, acceptées, rejetées, et un aperçu. **Rien n'est encore
   enregistré.**
3. **Confirmer l'import**.

![Vérification avant import](captures/02-verification-import.png)

Une ligne rejetée est expliquée, ligne par ligne : on corrige le fichier et on
le recharge. **Télécharger le modèle** donne les colonnes attendues ;
**Copier / Coller** accepte un extrait collé depuis Excel ; **Reprendre d'une
campagne** recopie la grille d'une campagne précédente.

> Le bandeau « Lecture ERP indisponible » signale seulement que la lecture
> directe de l'ERP n'est pas branchée ; le chargement de fichier, lui,
> fonctionne toujours.

Une fois confirmés, les articles forment le référentiel de la campagne.

![Le référentiel articles](captures/03-articles.png)

---

## 3. Passer en comptage

Le bouton bleu en haut de chaque écran fait avancer la campagne. Avant de
confirmer, la fenêtre dit **ce qui manque** (s'il manque quelque chose) et
**ce qui sera figé définitivement**.

![Passer en comptage](captures/04-passer-en-comptage.png)

---

## 4. Charger puis geler le stock ERP

**Stock ERP → Charger un fichier**, puis **Geler le stock ERP**. Le stock gelé
est la référence unique de la campagne : tout écart se mesure contre lui.
Tant qu'il n'est pas gelé, l'application n'affiche ni écart ni avancement.

![Stock ERP gelé](captures/05-stock-erp.png)

Les journaux de comptage, un par emplacement, sont créés à partir du stock.

---

## 5. Importer les journaux de comptage

**Journaux de comptage → onglet Import ERP → Charger un fichier.** Chaque
journal importé passe ses emplacements au statut **Posté** ; l'avancement
monte en haut de l'écran. Un rechargement remplace les quantités importées
sans jamais effacer une correction manuelle.

![Journaux de comptage](captures/06-journaux.png)

---

## 6. Passer en analyse & ajustements

Quand tous les journaux sont postés, le bouton **Passer en analyse &
ajustements** est disponible. La fenêtre rappelle ce qui va se figer : les
journaux de comptage et le référentiel des emplacements.

![Passer en analyse](captures/07-passer-en-analyse.png)

---

## 7. Poser les ajustements

**Ajustements → Charger un fichier.** Un ajustement est un mouvement réel
enregistré après le comptage (un recomptage, des pièces retrouvées…). Il
**s'ajoute au comptage** pour donner le stock physique : il réduit l'écart
qu'il explique.

![Ajustements](captures/08-ajustements.png)

---

## 8. Lire les écarts

**Écarts.** Le bandeau du haut donne les chiffres de la campagne ; la flèche
fait défiler ses trois pages (avancement, stock et écarts, couverture).

![Écarts — les indicateurs](captures/09-ecarts.png)

Trois indicateurs, à lire **ensemble** :

- **Fiabilité nette** : les excédents compensent les manques. C'est la mesure
  comptable, et la plus flatteuse.
- **Fiabilité brute** : chaque erreur compte, dans les deux sens. C'est celle
  qu'on pilote.
- **IRA** : la part des articles comptés juste, sans tenir compte des montants.
  Elle mesure la qualité du processus.

**Perte sèche ou simple transfert ?** Une pièce comptée à un autre emplacement
que celui de l'ERP crée un « −10 ici, +10 là » : ce n'est pas une perte. La
carte chiffre cette part ; la vue **par référence** l'annule, la vue **par
emplacement** la montre.

![Transferts](captures/10-transfert.png)

La grille liste les écarts, les manques d'abord. La colonne **Avant ajust.**
montre l'écart tel que le comptage seul le donnait ; le badge **au-delà des
seuils** repère les écarts matériels. Cliquer une quantité ouvre sa
décomposition ; **Excel** et **PDF** exportent la grille (le PDF ne garde que
les lignes en écart).

![La grille des écarts](captures/11-ecarts-grille.png)

---

## 9. Affecter les causes

**Depuis la grille Écarts**, cochez une ou plusieurs lignes, puis
**Affecter une cause aux N ligne(s)**.

![Sélection d'un lot](captures/12-selection-lot.png)

Choisissez la cause dans le référentiel du site et écrivez un commentaire. Sur
un lot, un commentaire laissé vide ne touche pas aux commentaires déjà écrits.

![Une cause pour un lot](captures/13-cause-lot.png)

**Analyses et causes → Causes** reprend toutes les lignes : on y modifie la
cause et le commentaire directement dans la grille. La barre du haut montre la
**part de l'écart encore sans cause**, qui doit descendre à zéro sur les écarts
matériels.

![Analyses et causes](captures/14-causes.png)

Le bouton **Proposer des causes par IA** suggère une cause, avec sa confiance
et sa justification, à côté de la décision et jamais à sa place : c'est vous
qui acceptez ou non.

---

## 10. Clôturer

**Passer en clôturée** fige tout. Deux conditions :

1. chaque **écart matériel** a une cause, ou une acceptation explicite ;
2. la campagne a été **publiée** dans le catalogue Unity Catalog (job de
   publication).

La fenêtre de clôture liste ce qui reste à faire. Après la clôture, la campagne
se consulte et s'exporte, mais ne se modifie plus.

---

## Les réflexes utiles

| Besoin | Où |
|---|---|
| Ne voir que mes entrepôts et mes zones | Interrupteur **Mon périmètre**, en haut de chaque écran |
| Ne voir que les références que je suis | Bouton **Mes références**, sur Stock ERP et Écarts |
| Savoir qui a fait quoi, et quand | **Audit** |
| Poser une question sur la campagne | **Assistant** |
| Exporter le dossier complet | **Exporter** |
| Continuer sans l'application, sur Excel | **Repli** : un classeur qui refait le calcul par formules |

**Pour s'entraîner**, le [jeu de données simple](../../fixtures/jeu-simple/README.md)
se charge en sept fichiers et donne des chiffres connus d'avance : 25 000 € de
stock ERP, un écart net de −4 235 €, trois écarts matériels.
