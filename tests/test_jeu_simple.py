"""Le jeu de données simple, chargé comme un utilisateur le chargerait.

`fixtures/jeu-simple/` est la campagne qu'on importe pour découvrir
l'application, la montrer ou former quelqu'un. Sa promesse tient en deux mots :
**importable tel quel**. Ce contrôle la tient de trois façons.

* Chaque fichier passe par le **vrai importeur**, sans une ligne refusée ni un
  avertissement : un jeu de démonstration qui affiche une erreur au premier
  dépôt enseigne surtout qu'il ne faut pas lui faire confiance.
* Le processus est celui de l'écran, **changements de phase compris** :
  création par le service, passage en comptage, gel du stock, passage en
  analyse. Aucun `UPDATE campaign SET status` : un jeu qui ne se chargerait
  qu'en forçant la phase ne serait pas importable par quelqu'un qui n'a que
  l'interface.
* Les chiffres de l'application sont confrontés à `attendu.json`, calculé à la
  main — **et** le README qui les cite à l'utilisateur est confronté au même
  fichier. Cette seconde moitié ne demande aucune base : elle tourne partout,
  y compris là où PostgreSQL manque. Un README juste à la création puis oublié derrière une
  modification du jeu ferait chercher à quelqu'un, calculette en main, une
  erreur qui n'existe que dans la documentation.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
from tests.early_count_db import disposable_database

from inventory.domain.enums import CampaignStatus

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "jeu-simple"
ATTENDU = json.loads((FIXTURES / "attendu.json").read_text(encoding="utf-8"))
README = (FIXTURES / "README.md").read_text(encoding="utf-8")

#: Dans l'ordre du README, qui est l'ordre des phases.
PREPARATION = ("01-articles.csv",)
STOCK = "02-stock-erp.csv"
JOURNAUX = (
    "03a-journal-CPT-MAG-01.csv",
    "03b-journal-CPT-MAG-02.csv",
    "03c-journal-CPT-ATL-01.csv",
)
AJUSTEMENTS = ("04a-ajustements-AJU-01.csv", "04b-ajustements-AJU-02.csv")


@pytest.fixture(scope="module")
def db():
    with disposable_database("inventaire_jeu_simple") as database:
        yield database


@pytest.fixture(scope="module")
def charge(db):
    """Le parcours de l'utilisateur, geste pour geste."""
    from inventory.config import get_settings
    from inventory.services.campaign_service import CampaignService
    from inventory.services.context import ServiceContext
    from inventory.services.import_service import ImportService

    ctx = ServiceContext(actor="demo", db=db, settings=get_settings())
    campagnes = CampaignService(ctx)
    imports = ImportService(ctx)
    # L'archivage des pièces n'est pas ce qui se vérifie ici, et il dépend d'un
    # stockage que l'environnement de test n'a pas forcément.
    imports.batches.archive = lambda *a, **k: None

    # Les seuils sont ceux d'une campagne créée depuis l'écran : le README
    # promet qu'aucun réglage n'est nécessaire pour retrouver ses chiffres.
    campagne = campagnes.create(
        code=ATTENDU["campagne"]["code"],
        label="Démonstration",
        count_date=dt.date.fromisoformat(ATTENDU["campagne"]["dateDeComptage"]),
    )
    rapports: dict[str, object] = {}

    def importer(importeur, fichier: str) -> None:
        rapports[fichier] = importeur(
            campagne, mode="file",
            payload=(FIXTURES / fichier).read_bytes(), filename=fichier,
        )

    for fichier in PREPARATION:
        importer(imports.import_items, fichier)
    campagne = campagnes.transition(campagne.id, CampaignStatus.COUNTING)

    importer(imports.import_book_stock, STOCK)
    campagne = imports.freeze_book_stock(campagne)
    for fichier in JOURNAUX:
        importer(imports.import_journal_lines, fichier)
    campagne = campagnes.transition(campagne.id, CampaignStatus.ANALYSIS)

    for fichier in AJUSTEMENTS:
        importer(imports.import_adjustments, fichier)

    ctx.forget_progress(campagne.id)
    return ctx, campagne, rapports


def _decimal(valeur: str) -> Decimal:
    """Un nombre tel que le README l'écrit : virgule, signe moins typographique."""
    return Decimal(valeur.replace("−", "-").replace(" ", "").replace(",", "."))


# --------------------------------------------------------------------------- #
# Importable tel quel
# --------------------------------------------------------------------------- #

@pytest.mark.postgres
class TestChaqueFichierPasseSansRien:
    @pytest.mark.parametrize(
        "fichier", [*PREPARATION, STOCK, *JOURNAUX, *AJUSTEMENTS]
    )
    def test_aucune_ligne_refusee(self, charge, fichier):
        _, _, rapports = charge
        rapport = rapports[fichier]
        assert rapport.errors == [], rapport.errors[:3]
        assert rapport.rows_rejected == 0

    @pytest.mark.parametrize(
        "fichier", [*PREPARATION, STOCK, *JOURNAUX, *AJUSTEMENTS]
    )
    def test_aucun_avertissement(self, charge, fichier):
        """Un avertissement au premier dépôt se lit comme une erreur."""
        _, _, rapports = charge
        assert rapports[fichier].warnings == []

    @pytest.mark.parametrize(
        ("fichier", "lignes"),
        [("01-articles.csv", 11), ("02-stock-erp.csv", 10),
         ("03a-journal-CPT-MAG-01.csv", 5), ("03b-journal-CPT-MAG-02.csv", 2),
         ("03c-journal-CPT-ATL-01.csv", 5),
         ("04a-ajustements-AJU-01.csv", 1), ("04b-ajustements-AJU-02.csv", 1)],
    )
    def test_chaque_ligne_est_retenue(self, charge, fichier, lignes):
        _, _, rapports = charge
        assert rapports[fichier].rows_accepted == lignes


@pytest.mark.postgres
class TestLeProcessusEstCeluiDeLEcran:
    def test_la_campagne_finit_en_analyse(self, charge):
        _, campagne, _ = charge
        assert campagne.status is CampaignStatus.ANALYSIS

    def test_le_stock_erp_est_gele(self, charge):
        """Sans gel, ni écart ni avancement : la promesse du README tomberait."""
        _, campagne, _ = charge
        assert campagne.book_stock_frozen_at is not None

    def test_les_trois_journaux_sont_postes(self, charge):
        """C'est ce qui autorise le passage en analyse : un journal non posté
        le bloque, et le README ne prévoit aucun geste pour le débloquer."""
        from inventory.domain.enums import JournalStatus

        ctx, campagne, _ = charge
        statuts = {j.status for j in ctx.journals.list(campagne.id)}
        assert statuts == {JournalStatus.POSTED}

    def test_cinq_emplacements_sans_fichier_d_emplacements(self, charge):
        """Le README dit que l'application les crée : ils doivent exister."""
        ctx, campagne, _ = charge
        cles = {(j.warehouse_id, j.location_id) for j in ctx.journals.list(campagne.id)}
        assert cles == {
            ("MAG", "A01"), ("MAG", "A02"), ("MAG", "B01"),
            ("ATL", "L01"), ("ATL", "L02"),
        }


# --------------------------------------------------------------------------- #
# Les chiffres
# --------------------------------------------------------------------------- #

@pytest.mark.postgres
class TestLesChiffresSontCeuxCalculesALaMain:
    @pytest.mark.parametrize("mesure", sorted(ATTENDU["kpis"]))
    def test_indicateur(self, charge, mesure):
        from inventory.services.analysis_service import AnalysisService

        ctx, campagne, _ = charge
        kpis = AnalysisService(ctx).kpis(campagne).as_dict()
        assert kpis[mesure] == pytest.approx(ATTENDU["kpis"][mesure]), mesure

    @pytest.mark.parametrize("article", sorted(ATTENDU["articles"]))
    def test_article(self, charge, article):
        from inventory.domain.variance import is_material
        from inventory.services.analysis_service import AnalysisService

        ctx, campagne, _ = charge
        ligne = next(
            v for v in AnalysisService(ctx).variances(campagne, granularity="item")
            if v.item_number == article
        )
        attendu = ATTENDU["articles"][article]
        assert ligne.book_qty == attendu["stockErp"]
        assert ligne.counted_qty == attendu["compte"]
        assert ligne.physical_qty - ligne.counted_qty == attendu["ajuste"]
        assert ligne.variance_qty == attendu["ecartQte"]
        assert ligne.variance_value == Decimal(str(attendu["ecartValeur"]))
        assert is_material(
            ligne, campagne.threshold_for(ligne.item_type)
        ) is attendu["materiel"]

    def test_le_transfert_se_voit_et_s_annule(self, charge):
        """S-107 : zéro à l'article, 440 € déplacés entre deux emplacements."""
        from inventory.services.analysis_service import AnalysisService

        ctx, campagne, _ = charge
        transferts = {
            r["itemNumber"]: r for r in AnalysisService(ctx).transfers(campagne)["rows"]
        }
        assert set(transferts) == set(ATTENDU["transferts"])
        for article, attendu in ATTENDU["transferts"].items():
            assert transferts[article]["netValue"] == 0
            assert transferts[article]["transferValue"] == attendu["valeurTransferee"]
            assert transferts[article]["locations"] == attendu["emplacements"]


# --------------------------------------------------------------------------- #
# Le README dit ce que l'application montre
# --------------------------------------------------------------------------- #

def _lignes_du_tableau() -> dict[str, list[str]]:
    """Les lignes du tableau « article par article », par référence."""
    lignes = {}
    for ligne in README.splitlines():
        if re.match(r"^\| S-1\d\d \|", ligne):
            cellules = [c.strip() for c in ligne.strip("|").split("|")]
            lignes[cellules[0]] = cellules
    return lignes


class TestLeReadmeCiteLesMemesChiffres:
    def test_le_tableau_porte_chaque_article(self):
        assert set(_lignes_du_tableau()) == set(ATTENDU["articles"])

    @pytest.mark.parametrize("article", sorted(ATTENDU["articles"]))
    def test_chaque_ligne_du_tableau(self, article):
        cellules = _lignes_du_tableau()[article]
        stock, compte, ajuste, ecart_qte, ecart_val, materiel = cellules[4:10]
        attendu = ATTENDU["articles"][article]
        assert _decimal(stock) == attendu["stockErp"]
        assert _decimal(compte) == attendu["compte"]
        assert _decimal(ajuste) == attendu["ajuste"]
        assert _decimal(ecart_qte) == attendu["ecartQte"]
        assert _decimal(ecart_val) == Decimal(str(attendu["ecartValeur"]))
        assert (materiel == "oui") is attendu["materiel"]

    @pytest.mark.parametrize(
        ("libelle", "cle", "format_"),
        [
            ("Stock ERP", "bookValue", "{:,.2f} €"),
            ("Stock physique", "physicalValue", "{:,.2f} €"),
            ("Écart net", "netVarianceValue", "{:,.2f} €"),
            ("Écart brut", "grossVarianceValue", "{:,.2f} €"),
            ("Écart compté, avant ajustements", "countedVarianceValue", "{:,.2f} €"),
        ],
    )
    def test_les_montants_du_tableau_des_chiffres(self, libelle, cle, format_):
        """Écrits à la française : espace pour les milliers, virgule décimale."""
        ligne = next(
            ligne for ligne in README.splitlines() if ligne.startswith(f"| {libelle}")
        )
        montant = format_.format(ATTENDU["kpis"][cle])
        francais = (
            montant.replace(",", " ").replace(".", ",").replace("-", "−")
        )
        assert francais in ligne, (libelle, francais)

    def test_les_fiabilites_et_l_ira(self):
        kpis = ATTENDU["kpis"]
        for libelle, valeur in (
            ("Fiabilité nette", kpis["netReliabilityValue"]),
            ("Fiabilité brute", kpis["grossReliabilityValue"]),
        ):
            ligne = next(x for x in README.splitlines() if x.startswith(f"| {libelle}"))
            assert f"{valeur * 100:.2f} %".replace(".", ",") in ligne, libelle
        ira = next(x for x in README.splitlines() if x.startswith("| IRA"))
        assert f"{kpis['accurateLineCount']} / {kpis['lineCount']}" in ira

    def test_les_lignes_materielles(self):
        ligne = next(
            x for x in README.splitlines() if x.startswith("| Lignes matérielles")
        )
        assert f"**{ATTENDU['kpis']['materialLineCount']}**" in ligne
        for article, attendu in ATTENDU["articles"].items():
            assert (article in ligne) is attendu["materiel"], article


# --------------------------------------------------------------------------- #
# Ce que le jeu promet de ne pas contenir
# --------------------------------------------------------------------------- #

class TestCeQueLeJeuNeContientPas:
    """Le README le promet ; un ajout distrait le romprait sans bruit."""

    def _texte(self) -> str:
        return "\n".join(
            p.read_text(encoding="utf-8") for p in sorted(FIXTURES.glob("*.csv"))
        )

    def test_pas_d_emplacement_generique(self):
        assert "GENERIQUE" not in self._texte()
        assert "B06VRAC" not in self._texte()

    def test_pas_de_prix_nul(self):
        import csv

        with (FIXTURES / "01-articles.csv").open(encoding="utf-8") as fh:
            prix = [
                _decimal(r["Prix standard (€)"])
                for r in csv.DictReader(fh, delimiter=";")
            ]
        assert prix and all(p > 0 for p in prix)

    def test_pas_d_exclusion_ni_de_nomenclature(self):
        en_tete = (FIXTURES / "01-articles.csv").read_text(encoding="utf-8")
        assert "Exclusion" not in en_tete.splitlines()[0]
        assert not list(FIXTURES.glob("*nomenclature*"))

    def test_pas_de_precomptage(self):
        """Aucun journal de comptage avancé : ils sont tous du jour J."""
        for fichier in JOURNAUX:
            texte = (FIXTURES / fichier).read_text(encoding="utf-8")
            assert "2026-12-04" in texte
            assert all(
                ";2026-12-04;" in ligne for ligne in texte.splitlines()[1:]
            ), fichier
