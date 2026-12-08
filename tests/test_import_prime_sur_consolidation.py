"""Le journal GENERIQUE importé prime sur la consolidation.

Ce qui se passait
-----------------
La consolidation des zones remplit le journal ``B06VRAC / GENERIQUE``.
L'exploitant le porte dans l'ERP, l'y corrige s'il le faut, le poste — et
l'extraction suivante le rapporte par l'import des journaux de comptage.

Ce retour ne servait à rien. Deux mécanismes le neutralisaient :

* la consolidation écrit une valeur « manuelle », et une valeur manuelle prime
  sur une valeur importée — la règle qui protège une correction humaine
  protégeait aussi un calcul ;
* tant que le journal n'était pas posté, les écarts **recalculaient** la
  consolidation à chaque lecture et l'écrivaient par-dessus le journal.

Le chiffre corrigé dans l'ERP n'arrivait donc jamais dans les écarts.

La règle
--------
**Une fois le journal importé, ses quantités priment — et les dernières
importées remplacent les précédentes.** Le dernier geste l'emporte : consolider
de nouveau réécrit le journal, jusqu'au prochain import.

Ce que ces contrôles fixent :

* les écarts lisent les quantités importées, posté ou non ;
* une retouche de feuille après l'import ne les déplace plus ;
* un second import remplace le premier ;
* un article que la consolidation comptait et que le fichier ne rapporte pas
  n'est plus compté — et le rapport le nomme ;
* une correction saisie à la main, elle, survit à l'import ;
* consolider de nouveau, ou supprimer le comptage du journal, rend la main à la
  consolidation ;
* tout autre journal garde la règle de toujours.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import ClassVar

import pytest

from inventory.db import new_id
from inventory.domain.enums import DataSource, JournalStatus
from inventory.domain.models import CountJournalLine
from inventory.services.import_round_trip import (
    consolidation_findings,
    held_values,
    round_trip_findings,
)

WH, LOC = "B06VRAC", "GENERIQUE"

ARTICLES_CSV = """\
Numéro d'article;Nom du produit;Type produit;Catégorie;Programme;Unité;Prix standard (€);Exclusion
P-1;Vis;Composant;;;PCE;1,00;
P-2;Écrou;Composant;;;PCE;2,00;
P-3;Rondelle;Composant;;;PCE;3,00;
S-1;Palette en magasin;Composant;;;PCE;5,00;
"""
EMPLACEMENTS_CSV = """\
Entrepôt;Emplacement;Zone logistique;Type;Statut
B06VRAC;GENERIQUE;GENERIQUE;Vrac;Actif
MAG;A01;MAG;Vrac;Actif
"""
FEUILLES_CSV = """\
Feuille;Numéro d'article;Section;Unité de comptage
ZONE-1;P-1;Bord de ligne;PCE
ZONE-1;P-2;Bord de ligne;PCE
ZONE-1;P-3;Bord de ligne;PCE
"""
STOCK_CSV = """\
Numéro d'article;Entrepôt;Emplacement;Stock physique;Unité;Coût unitaire (€)
P-1;B06VRAC;GENERIQUE;10;PCE;1,00
P-2;B06VRAC;GENERIQUE;20;PCE;2,00
P-3;B06VRAC;GENERIQUE;30;PCE;3,00
S-1;MAG;A01;100;PCE;5,00
"""
#: Ce que les feuilles portent — donc ce que la consolidation donne.
FEUILLES = {"P-1": "10", "P-2": "20", "P-3": "30"}
CONSOLIDE = {"P-1": Decimal(10), "P-2": Decimal(20), "P-3": Decimal(30)}

ENTETE = (
    "Journal ERP;Date de comptage;Entrepôt;Emplacement;Numéro d'article;"
    "Stock ERP;Quantité comptée;Unité;Est posté ERP;Type de journal\n"
)


def journal_csv(quantites: dict[str, str], *, poste: bool = False) -> str:
    """Le journal GENERIQUE tel que l'ERP le rapporte."""
    return ENTETE + "".join(
        f"NPEM-VRAC;2026-12-04;{WH};{LOC};{article};0;{qty};PCE;"
        f"{'Oui' if poste else 'Non'};INVV\n"
        for article, qty in quantites.items()
    )


#: L'ERP a corrigé P-1 (10 → 12) et P-2 (20 → 18) ; P-3 est revenu tel quel.
RETOUR = {"P-1": "12", "P-2": "18", "P-3": "30"}
IMPORTE = {"P-1": Decimal(12), "P-2": Decimal(18), "P-3": Decimal(30)}


# =============================================================================
# Le rapport d'import, sans base
# =============================================================================
J = "journal-generique"


def _ligne(article: str, *, manuel=None, importe=None, source=DataSource.MANUAL):
    return CountJournalLine(
        id=new_id(), journal_id=J, campaign_id="c", item_number=article,
        qty_manual=None if manuel is None else Decimal(manuel),
        qty_imported=None if importe is None else Decimal(importe),
        unit="PCE", source=source,
    )


def _importees(quantites: dict[str, str], journal: str = J) -> list[CountJournalLine]:
    return [
        CountJournalLine(
            id=new_id(), journal_id=journal, campaign_id="c", item_number=a,
            qty_imported=Decimal(q), unit="PCE", source=DataSource.ERP_IMPORT,
        )
        for a, q in quantites.items()
    ]


class TestCeQueLApplicationTenaitAvantLImport:
    def test_une_correction_saisie_est_conservee(self):
        conservees, consolidees = held_values(
            {J: [_ligne("P-1", manuel="7")]}, enforced=set()
        )
        assert conservees == {(J, "P-1"): Decimal(7)}
        assert consolidees == {}

    def test_une_ligne_de_consolidation_cede(self):
        conservees, consolidees = held_values(
            {J: [_ligne("P-1", manuel="10", source=DataSource.CONSOLIDATION)]},
            enforced=set(),
        )
        assert conservees == {}
        assert consolidees == {(J, "P-1"): Decimal(10)}

    def test_une_ligne_importee_seule_n_est_dans_aucun_lot(self):
        assert held_values(
            {J: [_ligne("P-1", importe="10", source=DataSource.ERP_IMPORT)]},
            enforced=set(),
        ) == ({}, {})

    def test_un_forcage_au_stock_erp_non_plus(self):
        assert held_values(
            {J: [_ligne("P-1", manuel="10", source=DataSource.SYSTEM)]},
            enforced={J},
        ) == ({}, {})

    def test_mais_une_valeur_systeme_hors_forcage_reste_conservee(self):
        conservees, _ = held_values(
            {J: [_ligne("P-1", manuel="10", source=DataSource.SYSTEM)]},
            enforced=set(),
        )
        assert conservees == {(J, "P-1"): Decimal(10)}


class TestLeRapportDitCeQueLImportRemplace:
    CONSOLIDEES: ClassVar[dict] = {(J, a): q for a, q in CONSOLIDE.items()}

    def test_rien_a_dire_sans_consolidation(self):
        constats, comptes = consolidation_findings({}, _importees(RETOUR))
        assert constats == []
        assert comptes == {"replaced": 0, "changed": 0, "dropped": 0}

    def test_il_compte_ce_qui_est_remplace_et_ce_qui_differe(self):
        _, comptes = consolidation_findings(self.CONSOLIDEES, _importees(RETOUR))
        assert comptes == {"replaced": 3, "changed": 2, "dropped": 0}

    def test_il_annonce_la_regle_en_tete(self):
        constats, _ = consolidation_findings(self.CONSOLIDEES, _importees(RETOUR))
        assert constats[0].message == (
            "Le journal avait été rempli par la consolidation : les quantités "
            "importées priment et la remplacent pour 3 article(s), dont 2 avec "
            "un chiffre différent."
        )

    def test_il_nomme_chaque_chiffre_qui_change(self):
        constats, _ = consolidation_findings(self.CONSOLIDEES, _importees(RETOUR))
        messages = [c.message for c in constats[1:]]
        assert messages == [
            "P-1 : la consolidation donnait 10, l'export en rapporte 12. "
            "La quantité importée s'applique.",
            "P-2 : la consolidation donnait 20, l'export en rapporte 18. "
            "La quantité importée s'applique.",
        ]

    def test_un_chiffre_identique_n_est_pas_un_constat(self):
        constats, _ = consolidation_findings(
            self.CONSOLIDEES, _importees({"P-1": "10", "P-2": "20", "P-3": "30"})
        )
        assert len(constats) == 1

    def test_il_ne_dit_plus_que_la_valeur_de_l_application_est_conservee(self):
        """Ce que l'ancien constat annonçait, et qui serait maintenant faux."""
        constats, _ = consolidation_findings(self.CONSOLIDEES, _importees(RETOUR))
        assert not any("conservée" in c.message for c in constats)

    def test_un_article_absent_du_fichier_est_nomme(self):
        constats, comptes = consolidation_findings(
            self.CONSOLIDEES, _importees({"P-1": "10"})
        )
        assert comptes == {"replaced": 1, "changed": 0, "dropped": 2}
        assert constats[-1].message == (
            "2 article(s) comptés par la consolidation sont absents du fichier "
            "et ne sont plus comptés dans ce journal : P-2, P-3. « Consolider "
            "et alimenter le journal » les y remet."
        )

    def test_un_journal_que_le_fichier_ne_touche_pas_ne_perd_rien(self):
        """L'export d'un autre journal ne dit rien de GENERIQUE."""
        constats, comptes = consolidation_findings(
            self.CONSOLIDEES, _importees({"S-1": "100"}, journal="autre-journal")
        )
        assert constats == []
        assert comptes["dropped"] == 0

    def test_la_liste_est_bornee_mais_pas_le_compte(self):
        beaucoup = {(J, f"P-{n:03d}"): Decimal(1) for n in range(50)}
        importees = _importees({f"P-{n:03d}": "2" for n in range(50)})

        constats, comptes = consolidation_findings(beaucoup, importees, reported=5)

        assert comptes["changed"] == 50
        assert len(constats) == 1 + 5

    def test_les_absents_au_dela_de_la_borne_sont_comptes(self):
        beaucoup = {(J, f"P-{n:03d}"): Decimal(1) for n in range(8)}
        constats, _ = consolidation_findings(
            beaucoup, _importees({"X": "1"}), reported=3
        )
        assert "P-000, P-001, P-002 et 5 autre(s)" in constats[-1].message

    def test_une_correction_saisie_garde_son_constat_de_toujours(self):
        """La règle ne change que pour la consolidation."""
        constats, combien = round_trip_findings(
            {(J, "P-1"): Decimal(7)}, _importees({"P-1": "12"})
        )
        assert combien == 1
        assert "La valeur de l'application est conservée" in constats[0].message


# =============================================================================
# De bout en bout
# =============================================================================
@pytest.fixture(scope="module")
def db():
    from tests.early_count_db import disposable_database

    with disposable_database("inventaire_import_prime") as database:
        yield database


@pytest.fixture
def site(db):
    """Une zone GENERIQUE comptée et terminée, un journal prêt à la recevoir."""
    from tests.early_count_db import make_campaign

    from inventory.config import get_settings
    from inventory.domain.enums import CampaignStatus
    from inventory.domain.models import Campaign, LocationKey
    from inventory.services.analysis_service import AnalysisService
    from inventory.services.consolidation_service import ConsolidationService
    from inventory.services.context import ServiceContext
    from inventory.services.counting_service import CountingService
    from inventory.services.generic_service import GenericService
    from inventory.services.import_service import ImportService
    from inventory.services.zone_service import ZoneService

    campaign_id = make_campaign(db, f"IMP-{uuid.uuid4().hex[:8]}")
    campagne = Campaign(
        id=campaign_id, code="IMP-TEST", label="Import et consolidation",
        count_date=dt.date(2026, 12, 4), status=CampaignStatus.PREPARATION,
        created_by="test", created_at=dt.datetime(2026, 12, 1, tzinfo=dt.UTC),
    )
    ctx = ServiceContext(actor="test", db=db, settings=get_settings())
    imports = ImportService(ctx)
    imports.batches.archive = lambda *a, **k: None
    etat = SimpleNamespace(ctx=ctx, db=db, imports=imports)

    def charger(importeur, texte: str, nom: str = "fichier.csv"):
        rapport = importeur(
            etat.campagne, mode="file", payload=texte.encode("utf-8"), filename=nom
        )
        assert not rapport.errors, f"{nom} : {rapport.errors[:3]}"
        return rapport

    etat.campagne = campagne
    charger(imports.import_items, ARTICLES_CSV)
    charger(imports.import_locations, EMPLACEMENTS_CSV)
    ctx.forget_progress(campaign_id)
    ZoneService(ctx).create_zone(campagne, code="ZONE-1", passes=1)
    charger(imports.import_count_sheets, FEUILLES_CSV)

    with db.transaction() as conn:
        conn.execute(
            "UPDATE campaign SET status = 'COUNTING' WHERE id = %s", (campaign_id,)
        )
    etat.campagne = campagne.model_copy(update={"status": CampaignStatus.COUNTING})
    ctx.forget_progress(campaign_id)
    charger(imports.import_book_stock, STOCK_CSV)
    etat.campagne = imports.freeze_book_stock(etat.campagne)
    ctx.forget_progress(campaign_id)

    cle = LocationKey(warehouse_id=WH, location_id=LOC)
    if not any(j.key == cle for j in ctx.journals.list(campaign_id)):
        ctx.journals.ensure_journals(campaign_id, [cle], actor="test")

    etat.generique = GenericService(ctx)
    etat.consolidation = ConsolidationService(ctx)
    etat.comptage = CountingService(ctx)
    [etat.zone] = ctx.sheets.list_zones(campaign_id)

    def saisir(quantites: dict[str, str]) -> None:
        """Écrire les feuilles — la zone se rouvre s'il le faut, puis se ferme."""
        etat.generique.set_zone_closed(etat.campagne, etat.zone.id, closed=False)
        for feuille in ctx.sheets.list_sheets(campaign_id):
            etat.generique.upsert_sheet_lines(etat.campagne, feuille.id, [
                {"id": l.id, "item_number": l.item_number, "section": str(l.section),
                 "unit": l.unit, "qty": quantites[l.item_number]}
                for l in ctx.sheets.list_sheet_lines(feuille.id)
            ])
        etat.generique.set_zone_closed(etat.campagne, etat.zone.id, closed=True)

    def journal():
        return next(j for j in ctx.journals.list(campaign_id) if j.key == cle)

    def lignes() -> list[CountJournalLine]:
        return ctx.journals.list_lines(journal().id)

    def comptes() -> dict[str, Decimal]:
        """Ce que les écarts retiennent pour GENERIQUE, article par article.

        Un service d'analyse neuf à chaque lecture : il garde ses écarts en
        mémoire le temps d'une requête, et ces contrôles en font plusieurs.
        """
        return {
            ligne.item_number: ligne.counted_qty
            for ligne in AnalysisService(ctx).variances(
                etat.campagne, granularity="item_location"
            )
            if (ligne.warehouse_id, ligne.location_id) == (WH, LOC)
        }

    def importer(quantites: dict[str, str], *, poste: bool = False):
        return charger(
            imports.import_journal_lines, journal_csv(quantites, poste=poste),
            "journal-generique.csv",
        )

    etat.saisir, etat.journal, etat.lignes = saisir, journal, lignes
    etat.comptes, etat.importer, etat.charger = comptes, importer, charger
    saisir(FEUILLES)
    return etat


@pytest.mark.postgres
class TestAvantLImportLaConsolidationFaitFoi:
    """Le point de départ, pour que la suite prouve quelque chose."""

    def test_les_ecarts_suivent_les_feuilles_sans_rien_enregistrer(self, site):
        assert site.comptes() == CONSOLIDE

    def test_et_le_journal_enregistre_dit_la_meme_chose(self, site):
        site.consolidation.consolidate_and_save(site.campagne)

        assert {l.item_number: l.qty for l in site.lignes()} == CONSOLIDE
        assert {l.source for l in site.lignes()} == {DataSource.CONSOLIDATION}
        assert site.comptes() == CONSOLIDE

    def test_la_decomposition_montre_les_zones(self, site):
        """Tant que la consolidation fait foi, GENERIQUE s'explique par ses
        zones — et le journal lui-même n'y figure pas une seconde fois."""
        from inventory.services.analysis_service import AnalysisService

        site.consolidation.consolidate_and_save(site.campagne)
        lignes = AnalysisService(site.ctx)._counted_rows(site.campagne, "P-1")

        assert [(l["origin"], l["qty"], l["detail"]) for l in lignes] == [
            ("Bord de ligne", 10.0, "ZONE-1")
        ]

    def test_rien_ne_prime_encore(self, site):
        site.consolidation.consolidate_and_save(site.campagne)

        assert site.consolidation.import_prevails(site.campagne) is False
        assert site.consolidation.preview_consolidation(site.campagne)[
            "importPrevails"
        ] is False


@pytest.mark.postgres
class TestLImportPrimeSurLaConsolidationEnregistree:
    """Le cas demandé : consolidé, porté dans l'ERP, corrigé là-bas, revenu."""

    @pytest.fixture(autouse=True)
    def _consolide_puis_importe(self, site):
        site.consolidation.consolidate_and_save(site.campagne)
        self.rapport = site.importer(RETOUR)

    def test_les_ecarts_lisent_les_quantites_importees(self, site):
        assert site.comptes() == IMPORTE

    def test_le_journal_ne_porte_plus_que_l_import(self, site):
        lignes = site.lignes()
        assert {l.item_number: l.qty for l in lignes} == IMPORTE
        assert {l.source for l in lignes} == {DataSource.ERP_IMPORT}
        assert all(l.qty_manual is None for l in lignes)

    def test_chaque_article_n_y_figure_qu_une_fois(self, site):
        """Le défaut d'une campagne terrain : 245 articles comptés deux fois."""
        articles = [l.item_number for l in site.lignes()]
        assert sorted(articles) == sorted(set(articles))

    def test_les_quantites_comptees_ne_doublent_pas(self, site):
        comptees = {
            r["item_number"]: r["qty"]
            for r in site.ctx.journals.counted_quantities(site.campagne.id)
            if (r["warehouse_id"], r["location_id"]) == (WH, LOC)
        }
        assert comptees == IMPORTE

    def test_l_import_est_reconnu_comme_faisant_foi(self, site):
        assert site.consolidation.import_prevails(site.campagne) is True
        assert site.consolidation.journal_prevails(site.campagne) is True

    def test_l_ecran_de_consolidation_en_est_prevenu(self, site):
        apercu = site.consolidation.preview_consolidation(site.campagne)
        assert apercu["importPrevails"] is True
        # La consolidation, elle, reste calculée depuis les feuilles.
        assert {l["item_number"]: Decimal(str(l["qty"])) for l in apercu["lines"]} \
            == CONSOLIDE

    def test_le_rapport_dit_ce_qui_a_ete_remplace(self, site):
        messages = [w.message for w in self.rapport.warnings]
        assert any("les quantités importées priment" in m for m in messages)
        assert any(
            m.startswith("P-1 : la consolidation donnait 10, l'export en rapporte 12")
            for m in messages
        )
        assert not any("La valeur de l'application est conservée" in m for m in messages)

    def test_et_le_compte(self, site):
        assert self.rapport.details["consolidationSuperseded"] == {
            "replaced": 3, "changed": 2, "dropped": 0,
        }

    def test_la_trace_d_audit_le_garde(self, site):
        trace = next(
            t for t in site.ctx.audit.list(site.campagne.id, entity_type="count_journal")
            if "Import de" in t.summary
        )
        assert trace.after["consolidationSuperseded"]["replaced"] == 3

    def test_une_retouche_de_feuille_ne_deplace_plus_les_ecarts(self, site):
        """Ce que le recalcul en direct faisait, et ne doit plus faire."""
        site.saisir({"P-1": "999", "P-2": "999", "P-3": "999"})

        assert site.comptes() == IMPORTE

    def test_la_decomposition_montre_le_journal_et_non_les_zones(self, site):
        from inventory.services.analysis_service import AnalysisService

        lignes = AnalysisService(site.ctx)._counted_rows(site.campagne, "P-1")

        assert [(l["origin"], l["qty"]) for l in lignes] == [
            ("Journal de comptage", 12.0)
        ]
        assert lignes[0]["where"] == f"{WH} / {LOC}"
        assert "prime sur la consolidation" in lignes[0]["detail"]


@pytest.mark.postgres
class TestLImportPrimeAussiSansConsolidationEnregistree:
    """Le recalcul en direct seul : personne n'a cliqué « Consolider »."""

    def test_non_poste_il_prime_deja(self, site):
        site.importer(RETOUR)

        assert site.journal().status is JournalStatus.IN_PROGRESS
        assert site.comptes() == IMPORTE

    def test_poste_aussi(self, site):
        site.importer(RETOUR, poste=True)

        assert site.journal().status is JournalStatus.POSTED
        assert site.comptes() == IMPORTE

    def test_un_article_que_les_feuilles_comptent_seules_n_entre_pas(self, site):
        """Le journal importé est le comptage : ce qu'il ne porte pas n'y est pas."""
        site.importer({"P-1": "12"})

        comptes = site.comptes()
        assert comptes["P-1"] == Decimal(12)
        assert comptes.get("P-2", Decimal(0)) == 0
        assert comptes.get("P-3", Decimal(0)) == 0


@pytest.mark.postgres
class TestLesDernieresQuantitesImporteesRemplacentLesPrecedentes:
    def test_un_second_import_remplace_le_premier(self, site):
        site.consolidation.consolidate_and_save(site.campagne)
        site.importer(RETOUR)
        site.importer({"P-1": "13", "P-2": "17", "P-3": "31"})

        assert site.comptes() == {
            "P-1": Decimal(13), "P-2": Decimal(17), "P-3": Decimal(31),
        }
        assert len(site.lignes()) == 3

    def test_un_article_disparu_du_second_fichier_s_en_va(self, site):
        site.importer(RETOUR)
        site.importer({"P-1": "13"})

        assert {l.item_number for l in site.lignes()} == {"P-1"}

    def test_rien_ne_s_accumule(self, site):
        """Le jour J, l'extraction revient tous les quarts d'heure."""
        site.consolidation.consolidate_and_save(site.campagne)
        for _ in range(4):
            site.importer(RETOUR)

        assert len(site.lignes()) == 3
        assert site.comptes() == IMPORTE


@pytest.mark.postgres
class TestCeQueLeFichierNeRapportePas:
    @pytest.fixture(autouse=True)
    def _consolide_puis_importe_un_article(self, site):
        site.consolidation.consolidate_and_save(site.campagne)
        self.rapport = site.importer({"P-1": "12"})

    def test_n_est_plus_compte_dans_le_journal(self, site):
        assert {l.item_number: l.qty for l in site.lignes()} == {"P-1": Decimal(12)}

    def test_le_rapport_le_nomme(self, site):
        messages = [w.message for w in self.rapport.warnings]
        assert any(
            "2 article(s) comptés par la consolidation sont absents du fichier" in m
            and "P-2, P-3" in m
            for m in messages
        )
        assert self.rapport.details["consolidationSuperseded"] == {
            "replaced": 1, "changed": 1, "dropped": 2,
        }

    def test_les_lignes_parties_restent_en_base_marquees(self, site):
        """Retirées logiquement : la piste garde ce que le journal portait."""
        with site.db.transaction() as conn:
            parties = conn.execute(
                "SELECT item_number, source, qty_manual FROM count_journal_line "
                "WHERE journal_id = %s AND deleted_at IS NOT NULL",
                (site.journal().id,),
            ).fetchall()
        assert {(p["item_number"], p["source"]) for p in parties} == {
            (a, "CONSOLIDATION") for a in ("P-1", "P-2", "P-3")
        }

    def test_consolider_de_nouveau_les_y_remet(self, site):
        site.consolidation.consolidate_and_save(site.campagne)

        assert {l.item_number: l.qty for l in site.lignes()} == CONSOLIDE


@pytest.mark.postgres
class TestUneCorrectionSaisieSurvitALImport:
    """La règle ne retire rien à une décision humaine."""

    def _corriger(self, site, article: str, qty: str) -> None:
        ligne = next(l for l in site.lignes() if l.item_number == article)
        site.comptage.upsert_line(
            site.campagne, ligne.journal_id, line_id=ligne.id,
            item_number=article, qty=Decimal(qty),
        )

    def test_la_valeur_saisie_reste(self, site):
        site.consolidation.consolidate_and_save(site.campagne)
        self._corriger(site, "P-1", "7")

        site.importer(RETOUR)

        assert site.comptes() == {
            "P-1": Decimal(7), "P-2": Decimal(18), "P-3": Decimal(30),
        }

    def test_et_le_rapport_dit_qu_elle_est_conservee(self, site):
        site.consolidation.consolidate_and_save(site.campagne)
        self._corriger(site, "P-1", "7")

        rapport = site.importer(RETOUR)

        assert any(
            m.message.startswith("P-1 : l'application tient 7")
            and "La valeur de l'application est conservée" in m.message
            for m in rapport.warnings
        )
        assert rapport.details["consolidationSuperseded"]["replaced"] == 2

    def test_elle_porte_l_echo_de_l_erp_sans_doublon(self, site):
        site.consolidation.consolidate_and_save(site.campagne)
        self._corriger(site, "P-1", "7")
        site.importer(RETOUR)

        [ligne] = [l for l in site.lignes() if l.item_number == "P-1"]
        assert (ligne.qty_manual, ligne.qty_imported) == (Decimal(7), Decimal(12))
        assert ligne.source is DataSource.MANUAL


@pytest.mark.postgres
class TestLeDernierGesteLEmporte:
    def test_consolider_apres_l_import_rend_la_main_a_la_consolidation(self, site):
        site.importer(RETOUR)
        resultat = site.consolidation.consolidate_and_save(site.campagne)

        assert resultat["replacedImport"] is True
        assert site.comptes() == CONSOLIDE
        assert site.consolidation.import_prevails(site.campagne) is False

    def test_et_les_feuilles_refont_bouger_les_ecarts(self, site):
        site.importer(RETOUR)
        site.consolidation.consolidate_and_save(site.campagne)
        site.saisir({"P-1": "11", "P-2": "20", "P-3": "30"})

        assert site.comptes()["P-1"] == Decimal(11)

    def test_la_trace_dit_qu_un_import_a_ete_remplace(self, site):
        site.importer(RETOUR)
        site.consolidation.consolidate_and_save(site.campagne)

        trace = site.ctx.audit.list(
            site.campagne.id, entity_type="consolidation_run"
        )[0]
        assert trace.after["replacedImport"] is True
        assert "quantités importées de l'ERP" in trace.summary
        assert "sont remplacées" in trace.summary

    def test_sans_import_la_trace_n_en_parle_pas(self, site):
        resultat = site.consolidation.consolidate_and_save(site.campagne)

        trace = site.ctx.audit.list(
            site.campagne.id, entity_type="consolidation_run"
        )[0]
        assert resultat["replacedImport"] is False
        assert trace.after["replacedImport"] is False
        assert "remplacées" not in trace.summary

    def test_puis_un_nouvel_import_reprend_le_dessus(self, site):
        site.importer(RETOUR)
        site.consolidation.consolidate_and_save(site.campagne)
        site.importer(RETOUR)

        assert site.comptes() == IMPORTE

    def test_supprimer_le_comptage_du_journal_rend_aussi_la_main(self, site):
        site.importer(RETOUR)
        site.comptage.delete_journals(site.campagne, [site.journal().id])

        assert site.journal().status is JournalStatus.PENDING
        assert site.consolidation.import_prevails(site.campagne) is False
        assert site.comptes() == CONSOLIDE


@pytest.mark.postgres
class TestCeQuiFaitFoiSeLitDansLeJournal:
    """Le prédicat, au grain d'une ligne."""

    def _poser(self, site, **ligne) -> None:
        journal = site.journal()
        site.ctx.journals.replace_lines_for_journal(
            journal.id, site.campagne.id,
            [CountJournalLine(
                id=new_id(), journal_id=journal.id, campaign_id=site.campagne.id,
                item_number="P-1", unit="PCE", **ligne,
            )],
            actor="test",
        )
        site.ctx.journals.set_status(
            site.campagne.id, [journal.id], JournalStatus.IN_PROGRESS, actor="test"
        )

    def test_un_journal_vide_ne_porte_pas_d_import(self, site):
        assert site.ctx.journals.carries_import(site.journal().id) is False

    def test_une_ligne_importee_si(self, site):
        self._poser(site, qty_imported=Decimal(5), source=DataSource.ERP_IMPORT)
        assert site.ctx.journals.carries_import(site.journal().id) is True

    def test_une_ligne_de_consolidation_non(self, site):
        self._poser(site, qty_manual=Decimal(5), source=DataSource.CONSOLIDATION)
        assert site.ctx.journals.carries_import(site.journal().id) is False

    def test_ni_celle_qui_porte_l_echo_d_un_ancien_import(self, site):
        """L'état que laissait l'ancienne règle : il se résorbe au prochain
        import, et d'ici là rien ne change pour la campagne."""
        self._poser(
            site, qty_manual=Decimal(5), qty_imported=Decimal(6),
            source=DataSource.CONSOLIDATION,
        )
        assert site.ctx.journals.carries_import(site.journal().id) is False
        assert site.comptes() == CONSOLIDE

    def test_une_correction_qui_porte_un_echo_si(self, site):
        self._poser(
            site, qty_manual=Decimal(5), qty_imported=Decimal(6),
            source=DataSource.MANUAL,
        )
        assert site.ctx.journals.carries_import(site.journal().id) is True

    def test_une_ligne_importee_retiree_ne_compte_plus(self, site):
        self._poser(site, qty_imported=Decimal(5), source=DataSource.ERP_IMPORT)
        with site.db.transaction() as conn:
            conn.execute(
                "UPDATE count_journal_line SET deleted_at = now() WHERE journal_id = %s",
                (site.journal().id,),
            )
        assert site.ctx.journals.carries_import(site.journal().id) is False

    def test_l_import_d_un_autre_journal_ne_fait_pas_primer_celui_ci(self, site):
        site.charger(
            site.imports.import_journal_lines,
            ENTETE + "CPT-MAG;2026-12-04;MAG;A01;S-1;100;98;PCE;Non;INVV\n",
        )

        assert site.consolidation.import_prevails(site.campagne) is False
        assert site.comptes() == CONSOLIDE

    def test_un_journal_remis_en_attente_ne_prime_pas(self, site):
        """Ses lignes ne sont pas lues : il ne peut pas faire foi."""
        site.importer(RETOUR)
        site.ctx.journals.set_status(
            site.campagne.id, [site.journal().id], JournalStatus.PENDING, actor="test"
        )

        assert site.consolidation.import_prevails(site.campagne) is False

    def test_sans_journal_rien_ne_prime(self, site):
        with site.db.transaction() as conn:
            conn.execute(
                "DELETE FROM count_journal WHERE id = %s", (site.journal().id,)
            )

        assert site.consolidation.generic_journal(site.campagne) is None
        assert site.consolidation.import_prevails(site.campagne) is False
        assert site.consolidation.journal_prevails(site.campagne) is False


@pytest.mark.postgres
class TestUnJournalPosteResteLu:
    """La règle d'avant, qui tient toujours : posté, le journal fait foi."""

    def test_meme_rempli_par_la_seule_consolidation(self, site):
        site.consolidation.consolidate_and_save(site.campagne)
        site.ctx.journals.set_status(
            site.campagne.id, [site.journal().id], JournalStatus.POSTED,
            actor="test", posted_at=dt.datetime.now(dt.UTC),
        )
        site.saisir({"P-1": "999", "P-2": "999", "P-3": "999"})

        assert site.consolidation.import_prevails(site.campagne) is False
        assert site.consolidation.journal_prevails(site.campagne) is True
        assert site.comptes() == CONSOLIDE


@pytest.mark.postgres
class TestLesAutresJournauxNeChangentPas:
    def test_une_ligne_importee_ailleurs_garde_sa_regle(self, site):
        site.charger(
            site.imports.import_journal_lines,
            ENTETE + "CPT-MAG;2026-12-04;MAG;A01;S-1;100;98;PCE;Non;INVV\n",
        )
        magasin = next(
            j for j in site.ctx.journals.list(site.campagne.id)
            if j.warehouse_id == "MAG"
        )
        [ligne] = site.ctx.journals.list_lines(magasin.id)
        site.comptage.upsert_line(
            site.campagne, magasin.id, line_id=ligne.id, item_number="S-1",
            qty=Decimal(95),
        )

        rapport = site.charger(
            site.imports.import_journal_lines,
            ENTETE + "CPT-MAG;2026-12-04;MAG;A01;S-1;100;97;PCE;Non;INVV\n",
        )

        [ligne] = site.ctx.journals.list_lines(magasin.id)
        assert (ligne.qty_manual, ligne.qty_imported) == (Decimal(95), Decimal(97))
        assert rapport.details["consolidationSuperseded"] == {
            "replaced": 0, "changed": 0, "dropped": 0,
        }
