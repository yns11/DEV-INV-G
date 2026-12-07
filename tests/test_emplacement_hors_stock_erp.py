"""Écarter un emplacement que la campagne ne connaît que par son journal.

Le référentiel des emplacements naît du stock ERP. Un journal de comptage peut
pourtant arriver sur un emplacement où l'ERP ne porte rien — INV / 01 dans la
campagne qui a révélé le défaut : dix-neuf pièces comptées, zéro en stock ERP.
L'import lui créait un journal, ses quantités entraient dans les écarts, et il
ne figurait dans aucune liste : le désactiver était refusé comme « emplacement
inconnu dans cette campagne ».

Et la campagne était en analyse, où le périmètre des emplacements était gelé
avec leur référentiel.

Ce que ces contrôles fixent :

* un journal suffit à faire exister un emplacement — la liste le montre ;
* il se désactive, et sort alors des écarts ;
* le retrait reste possible **en analyse**, la réactivation non ;
* le référentiel des emplacements, lui, reste gelé en analyse ;
* rien n'est possible une fois la campagne clôturée.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from inventory.domain.enums import (
    CampaignStatus,
    DataSource,
    JournalKind,
    LocationStatus,
    LocationType,
)
from inventory.domain.journal_locations import (
    journal_only_locations,
    location_from_journal,
)
from inventory.domain.models import CountJournal, Location, LocationKey
from inventory.domain.workflow import mutability_of
from inventory.errors import ConflictError, FrozenError, NotFoundError

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "jeu-simple"
ENTETE = (
    "Journal ERP;Date de comptage;Entrepôt;Emplacement;Numéro d'article;"
    "Stock ERP;Quantité comptée;Unité;Est posté ERP;Type de journal"
)
INV_01 = LocationKey(warehouse_id="INV", location_id="01")


def _journal(wh: str, loc: str, kind: JournalKind = JournalKind.INVV) -> CountJournal:
    return CountJournal(
        id=str(uuid.uuid4()), campaign_id="c", warehouse_id=wh, location_id=loc,
        kind=kind,
    )


class TestLePerimetreSeDecideAussiEnAnalyse:
    @pytest.mark.parametrize(
        "status",
        [CampaignStatus.PREPARATION, CampaignStatus.COUNTING, CampaignStatus.ANALYSIS],
    )
    def test_ouvert_jusqu_a_l_analyse(self, status):
        assert mutability_of(status).location_scope

    def test_ferme_a_la_cloture(self):
        assert not mutability_of(CampaignStatus.CLOSED).location_scope

    def test_le_referentiel_reste_gele_en_analyse(self):
        """Retirer un emplacement n'est pas recharger le référentiel."""
        assert not mutability_of(CampaignStatus.ANALYSIS).locations

    def test_l_ecran_recoit_la_permission(self):
        assert mutability_of(CampaignStatus.ANALYSIS).as_dict()["locationScope"] is True
        assert mutability_of(CampaignStatus.CLOSED).as_dict()["locationScope"] is False


class TestUnJournalFaitExisterUnEmplacement:
    def test_il_est_actif_tant_que_personne_n_en_a_decide_autrement(self):
        location = location_from_journal(_journal("INV", "01"))
        assert location.key == INV_01
        assert location.status is LocationStatus.ACTIVE
        assert location.source is DataSource.ERP_IMPORT

    def test_son_type_suit_la_nature_du_journal(self):
        assert location_from_journal(
            _journal("INV", "01", JournalKind.INVE)
        ).type is LocationType.LABEL
        assert location_from_journal(
            _journal("INV", "01", JournalKind.INVV)
        ).type is LocationType.BULK

    def test_un_emplacement_du_referentiel_n_est_pas_repris(self):
        connu = {
            LocationKey(warehouse_id="MAG", location_id="A01"): Location(
                campaign_id="c", warehouse_id="MAG", location_id="A01"
            )
        }
        seuls = journal_only_locations(
            [_journal("MAG", "A01"), _journal("INV", "01")], connu
        )
        assert set(seuls) == {INV_01}


# --------------------------------------------------------------------------- #
# De bout en bout
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def db():
    from tests.early_count_db import disposable_database

    with disposable_database("inventaire_emplacement_hors_erp") as database:
        yield database


@pytest.fixture
def site(db):
    """Le jeu simple, plus S-101 compté 19 en INV / 01 — où l'ERP ne porte rien."""
    from inventory.config import get_settings
    from inventory.services.analysis_service import AnalysisService
    from inventory.services.campaign_service import CampaignService
    from inventory.services.context import ServiceContext
    from inventory.services.counting_service import CountingService
    from inventory.services.import_service import ImportService
    from inventory.services.referential_service import ReferentialService

    ctx = ServiceContext(actor="demo", db=db, settings=get_settings())
    campagnes = CampaignService(ctx)
    imports = ImportService(ctx)
    imports.batches.archive = lambda *a, **k: None

    etat = SimpleNamespace()
    etat.campagne = campagnes.create(
        code=f"EMP-{uuid.uuid4().hex[:8]}", label="Emplacement hors stock ERP",
        count_date=dt.date(2026, 12, 4),
    )

    def fichier(importeur, nom: str) -> None:
        importeur(
            etat.campagne, mode="file",
            payload=(FIXTURES / nom).read_bytes(), filename=nom,
        )

    fichier(imports.import_items, "01-articles.csv")
    etat.campagne = campagnes.transition(etat.campagne.id, CampaignStatus.COUNTING)
    fichier(imports.import_book_stock, "02-stock-erp.csv")
    etat.campagne = imports.freeze_book_stock(etat.campagne)
    for nom in (
        "03a-journal-CPT-MAG-01.csv",
        "03b-journal-CPT-MAG-02.csv",
        "03c-journal-CPT-ATL-01.csv",
    ):
        fichier(imports.import_journal_lines, nom)
    imports.import_journal_lines(
        etat.campagne, mode="file", filename="inv.csv",
        payload=(
            f"{ENTETE}\nCPT-INV;2026-12-04;INV;01;S-101;0;19;PCE;Oui;INVV\n"
            # Le même cas dans un entrepôt que le référentiel connaît déjà.
            "CPT-INV;2026-12-04;MAG;Z99;S-101;0;3;PCE;Oui;INVV\n"
        ).encode(),
    )

    def phase(status: CampaignStatus) -> None:
        etat.campagne = campagnes.transition(etat.campagne.id, status)
        ctx.forget_progress(etat.campagne.id)

    def ecarts() -> dict[tuple[str, str], Decimal]:
        """Le comptage de S-101, par emplacement, tel que les écarts le lisent."""
        frais = ServiceContext(actor="demo", db=db, settings=get_settings())
        return {
            (l.warehouse_id, l.location_id): l.counted_qty
            for l in AnalysisService(frais).variances(
                etat.campagne, granularity="item_location"
            )
            if l.item_number == "S-101"
        }

    def liste() -> dict[str, dict]:
        _, vues = ReferentialService(ctx).locations(etat.campagne)
        return {
            str(v.location.key): {
                "status": v.location.status,
                "journal": v.journal is not None,
                "journalOnly": v.journal_only,
            }
            for v in vues
        }

    comptage = CountingService(ctx)
    etat.ctx = ctx
    etat.phase = phase
    etat.ecarts = ecarts
    etat.liste = liste
    etat.retirer = lambda *cles: comptage.set_location_status(
        etat.campagne, list(cles), LocationStatus.DISABLED
    )
    etat.remettre = lambda *cles: comptage.set_location_status(
        etat.campagne, list(cles), LocationStatus.ACTIVE
    )
    return etat


@pytest.mark.postgres
class TestLEmplacementEstVisible:
    def test_son_comptage_entre_dans_les_ecarts(self, site):
        """Le point de départ : la ligne de la capture."""
        assert site.ecarts()[("INV", "01")] == Decimal("19")

    def test_il_figure_dans_la_liste_des_emplacements(self, site):
        ligne = site.liste()["INV / 01"]
        assert ligne == {
            "status": LocationStatus.ACTIVE, "journal": True, "journalOnly": True,
        }

    def test_les_emplacements_du_stock_erp_ne_sont_pas_marques(self, site):
        assert site.liste()["MAG / A01"]["journalOnly"] is False

    def test_la_liste_reste_triee(self, site):
        cles = list(site.liste())
        assert cles == sorted(cles)


@pytest.mark.postgres
class TestIlSEcarteEnAnalyse:
    """Le cas demandé : la campagne est en analyse, INV / 01 pèse dans les écarts."""

    def test_le_retrait_est_accepte(self, site):
        site.phase(CampaignStatus.ANALYSIS)
        rendu = site.retirer(INV_01)
        assert rendu == {"updated": 1, "journalsRemoved": 1, "journalsCreated": 0}

    def test_il_sort_des_ecarts(self, site):
        site.phase(CampaignStatus.ANALYSIS)
        site.retirer(INV_01)
        assert ("INV", "01") not in site.ecarts()

    def test_les_autres_emplacements_ne_bougent_pas(self, site):
        site.phase(CampaignStatus.ANALYSIS)
        avant = {k: v for k, v in site.ecarts().items() if k != ("INV", "01")}
        site.retirer(INV_01)
        assert site.ecarts() == avant

    def test_la_decision_se_garde_au_referentiel(self, site):
        """Le journal part : sans cette ligne, il ne resterait aucune trace."""
        site.phase(CampaignStatus.ANALYSIS)
        site.retirer(INV_01)
        assert site.liste()["INV / 01"] == {
            "status": LocationStatus.DISABLED, "journal": False, "journalOnly": False,
        }

    def test_la_piste_d_audit_dit_ce_qui_est_parti(self, site):
        site.phase(CampaignStatus.ANALYSIS)
        site.retirer(INV_01)
        evenement = next(
            e for e in site.ctx.audit.list(site.campagne.id)
            if e.entity_type == "location"
        )
        assert evenement.after["registeredFromJournal"] == ["INV / 01"]
        assert evenement.after["countedLinesRemoved"] == {"INV / 01": 1}

    def test_la_reactivation_est_refusee(self, site):
        """Elle recréerait un journal vide que l'analyse ne laisse plus remplir."""
        site.phase(CampaignStatus.ANALYSIS)
        site.retirer(INV_01)
        with pytest.raises(ConflictError):
            site.remettre(INV_01)
        assert site.liste()["INV / 01"]["status"] is LocationStatus.DISABLED

    def test_un_emplacement_du_stock_erp_se_retire_aussi(self, site):
        site.phase(CampaignStatus.ANALYSIS)
        site.retirer(LocationKey(warehouse_id="MAG", location_id="A01"))
        assert ("MAG", "A01") not in site.ecarts()

    def test_un_emplacement_sans_journal_ni_referentiel_reste_inconnu(self, site):
        site.phase(CampaignStatus.ANALYSIS)
        with pytest.raises(NotFoundError):
            site.retirer(LocationKey(warehouse_id="NULLE", location_id="PART"))


@pytest.mark.postgres
class TestEnComptage:
    def test_il_se_retire_et_se_remet(self, site):
        site.retirer(INV_01)
        assert ("INV", "01") not in site.ecarts()

        rendu = site.remettre(INV_01)
        assert rendu["journalsCreated"] == 1
        assert site.liste()["INV / 01"] == {
            "status": LocationStatus.ACTIVE, "journal": True, "journalOnly": False,
        }

    def test_son_entrepot_est_cree_sans_toucher_aux_autres(self, site):
        avant = {
            w.warehouse_id: (w.label, w.type)
            for w in site.ctx.referentials.list_warehouses(site.campagne.id)
        }
        assert "INV" not in avant
        site.retirer(INV_01)
        apres = {
            w.warehouse_id: (w.label, w.type)
            for w in site.ctx.referentials.list_warehouses(site.campagne.id)
        }
        assert "INV" in apres
        assert {k: v for k, v in apres.items() if k != "INV"} == avant

    def test_un_entrepot_deja_connu_n_est_pas_reecrit(self, site):
        """MAG existe, avec son type : un emplacement né d'un journal n'y change rien."""
        avant = {
            w.warehouse_id: (w.label, w.type)
            for w in site.ctx.referentials.list_warehouses(site.campagne.id)
        }
        site.retirer(LocationKey(warehouse_id="MAG", location_id="Z99"))
        apres = {
            w.warehouse_id: (w.label, w.type)
            for w in site.ctx.referentials.list_warehouses(site.campagne.id)
        }
        assert apres == avant
        assert site.liste()["MAG / Z99"]["status"] is LocationStatus.DISABLED


@pytest.mark.postgres
class TestUneFoisCloturee:
    def test_plus_rien_ne_se_retire(self, site):
        site.phase(CampaignStatus.ANALYSIS)
        with site.ctx.db.transaction() as conn:
            conn.execute(
                "UPDATE campaign SET status = 'CLOSED' WHERE id = %s",
                (site.campagne.id,),
            )
        site.campagne = site.campagne.model_copy(
            update={"status": CampaignStatus.CLOSED}
        )
        with pytest.raises(FrozenError):
            site.retirer(INV_01)
        assert site.ecarts()[("INV", "01")] == Decimal("19")
