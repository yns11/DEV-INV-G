"""Supprimer le comptage des journaux sélectionnés.

Un comptage arrivé par erreur — mauvais fichier, mauvais emplacement, journal
posté trop tôt — restait dans l'avancement et dans les écarts. La seule façon
de s'en débarrasser était de désactiver son emplacement, ce qui est une autre
décision : « cet emplacement n'est pas à compter », et non « ce comptage n'a
pas eu lieu ».

**Le journal reste, son contenu part.** La première version supprimait le
journal lui-même : cinquante-six journaux postés qu'on supprimait faisaient
cinquante-six journaux de moins dans la liste, alors qu'ils sont cinquante-six
journaux de plus à compter. Douze en attente et cinquante-six postés supprimés
doivent donner soixante-huit en attente.

Ce que ces contrôles fixent :

* les journaux choisis sont vidés et redeviennent « en attente », eux seuls ;
* le nombre de journaux ne change pas ;
* un nouvel import les remplit de nouveau ;
* la piste d'audit garde ce qui est parti ;
* un journal scellé, un journal d'une autre campagne, une campagne en analyse :
  refusés, et rien n'est touché.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from inventory.domain.enums import CampaignStatus, JournalStatus, LocationStatus
from inventory.errors import ConflictError, FrozenError, NotFoundError

pytestmark = pytest.mark.postgres

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "jeu-simple"
JOURNAUX = (
    "03a-journal-CPT-MAG-01.csv",
    "03b-journal-CPT-MAG-02.csv",
    "03c-journal-CPT-ATL-01.csv",
)


@pytest.fixture(scope="module")
def db():
    from tests.early_count_db import disposable_database

    with disposable_database("inventaire_suppression_journaux") as database:
        yield database


def _campagne(db, *, journaux: bool = True):
    from inventory.config import get_settings
    from inventory.services.campaign_service import CampaignService
    from inventory.services.context import ServiceContext
    from inventory.services.import_service import ImportService

    ctx = ServiceContext(actor="demo", db=db, settings=get_settings())
    campagnes = CampaignService(ctx)
    imports = ImportService(ctx)
    imports.batches.archive = lambda *a, **k: None
    etat = SimpleNamespace(ctx=ctx, campagnes=campagnes, imports=imports)
    etat.campagne = campagnes.create(
        code=f"SUP-{uuid.uuid4().hex[:8]}", label="Suppression de journaux",
        count_date=dt.date(2026, 12, 4),
    )

    def fichier(importeur, nom: str) -> None:
        importeur(
            etat.campagne, mode="file",
            payload=(FIXTURES / nom).read_bytes(), filename=nom,
        )

    etat.fichier = fichier
    fichier(imports.import_items, "01-articles.csv")
    etat.campagne = campagnes.transition(etat.campagne.id, CampaignStatus.COUNTING)
    fichier(imports.import_book_stock, "02-stock-erp.csv")
    etat.campagne = imports.freeze_book_stock(etat.campagne)
    if journaux:
        for nom in JOURNAUX:
            fichier(imports.import_journal_lines, nom)
    return etat


@pytest.fixture
def site(db):
    from inventory.config import get_settings
    from inventory.services.analysis_service import AnalysisService
    from inventory.services.context import ServiceContext
    from inventory.services.counting_service import CountingService
    from inventory.services.referential_service import ReferentialService

    etat = _campagne(db)
    ctx = etat.ctx
    comptage = CountingService(ctx)

    def journaux() -> dict[str, object]:
        return {str(j.key): j for j in ctx.journals.list(etat.campagne.id)}

    def comptes() -> dict[tuple[str, str, str], Decimal]:
        frais = ServiceContext(actor="demo", db=db, settings=get_settings())
        return {
            (l.item_number, l.warehouse_id, l.location_id): l.counted_qty
            for l in AnalysisService(frais).variances(
                etat.campagne, granularity="item_location"
            )
        }

    def emplacements() -> dict[str, dict]:
        _, vues = ReferentialService(ctx).locations(etat.campagne)
        return {
            str(v.location.key): {
                "status": v.location.status, "journal": v.journal is not None,
            }
            for v in vues
        }

    etat.journaux = journaux
    etat.comptes = comptes
    etat.emplacements = emplacements
    etat.supprimer = lambda *cles: comptage.delete_journals(
        etat.campagne, [journaux()[c].id for c in cles]
    )
    etat.supprimer_ids = lambda ids: comptage.delete_journals(etat.campagne, ids)
    return etat


class TestLesJournauxChoisisSontVides:
    def test_leurs_lignes_partent(self, site):
        journal = site.journaux()["MAG / A01"]
        assert len(site.ctx.journals.list_lines(journal.id)) == 3

        rendu = site.supprimer("MAG / A01")

        assert rendu == {"deleted": 1, "linesRemoved": 3}
        assert site.ctx.journals.list_lines(journal.id) == []

    def test_ils_redeviennent_en_attente(self, site):
        """Postés hier, à compter de nouveau aujourd'hui."""
        assert site.journaux()["MAG / A01"].status is JournalStatus.POSTED

        site.supprimer("MAG / A01")

        journal = site.journaux()["MAG / A01"]
        assert journal.status is JournalStatus.PENDING
        assert journal.posted_at is None

    def test_le_nombre_de_journaux_ne_change_pas(self, site):
        """Le cas signalé : 12 en attente + 56 postés supprimés = 68 en attente.

        Ici, sur le jeu simple : cinq journaux, tous postés ; en supprimer deux
        doit en laisser cinq, dont deux en attente — pas trois journaux.
        """
        avant = site.ctx.journals.progress(site.campagne.id)
        assert (avant["total"], avant["pending"]) == (5, 0)

        site.supprimer("MAG / A01", "MAG / A02")

        apres = site.ctx.journals.progress(site.campagne.id)
        assert apres["total"] == 5
        assert apres["pending"] == 2
        assert apres["complete"] == avant["complete"] - 2

    def test_un_journal_force_au_stock_erp_aussi(self, site):
        from inventory.services.counting_service import CountingService

        journal = site.journaux()["MAG / A01"]
        CountingService(site.ctx).set_status(
            site.campagne, [journal.id], JournalStatus.BOOK_ENFORCED
        )
        site.supprimer("MAG / A01")

        assert site.journaux()["MAG / A01"].status is JournalStatus.PENDING
        assert site.ctx.journals.list_lines(journal.id) == []

    def test_les_autres_ne_bougent_pas(self, site):
        def photo():
            return {
                cle: (j.status, len(site.ctx.journals.list_lines(j.id)))
                for cle, j in site.journaux().items() if cle != "MAG / A01"
            }

        avant = photo()
        site.supprimer("MAG / A01")
        assert photo() == avant

    def test_un_identifiant_cite_deux_fois_ne_compte_qu_une(self, site):
        jid = site.journaux()["MAG / A01"].id
        assert site.supprimer_ids([jid, jid]) == {"deleted": 1, "linesRemoved": 3}

    def test_leur_comptage_sort_des_ecarts(self, site):
        assert site.comptes()[("S-102", "MAG", "A01")] == Decimal("1180")
        site.supprimer("MAG / A01")
        # Le stock ERP y est toujours ; plus rien n'y est compté.
        assert site.comptes()[("S-102", "MAG", "A01")] == Decimal("0")


class TestLeJournalReste:
    def test_son_emplacement_garde_son_journal(self, site):
        site.supprimer("MAG / A01")
        assert site.emplacements()["MAG / A01"] == {
            "status": LocationStatus.ACTIVE, "journal": True,
        }

    def test_c_est_le_meme_journal(self, site):
        """Vidé, pas recréé : ce qui le désigne ailleurs le désigne toujours."""
        avant = site.journaux()["MAG / A01"].id
        site.supprimer("MAG / A01")
        assert site.journaux()["MAG / A01"].id == avant

    def test_un_nouvel_import_le_remplit(self, site):
        site.supprimer("MAG / A01")
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        assert site.journaux()["MAG / A01"].status is JournalStatus.POSTED
        assert site.comptes()[("S-102", "MAG", "A01")] == Decimal("1180")


class TestLaTraceReste:
    def test_la_piste_d_audit_nomme_ce_qui_est_parti(self, site):
        site.supprimer("MAG / A01")
        evenement = next(
            e for e in site.ctx.audit.list(site.campagne.id)
            if e.entity_type == "count_journal" and str(e.action) == "DELETE"
        )
        assert evenement.before["journals"] == [
            {"location": "MAG / A01", "status": "POSTED", "lines": 3}
        ]
        assert "1 journal(aux)" in evenement.summary
        assert "remis en attente" in evenement.summary
        assert "3 ligne(s)" in evenement.summary


class TestCeQuiEstRefuse:
    def test_un_journal_inconnu_et_rien_ne_part(self, site):
        """Tout ou rien : un identifiant faux n'emporte pas les vrais avec lui."""
        valide = site.journaux()["MAG / A01"].id
        with pytest.raises(NotFoundError):
            site.supprimer_ids([valide, str(uuid.uuid4())])
        assert site.journaux()["MAG / A01"].status is JournalStatus.POSTED
        assert len(site.ctx.journals.list_lines(valide)) == 3

    def test_le_journal_d_une_autre_campagne(self, site, db):
        """La permission porte sur la campagne de l'URL ; l'identifiant, non."""
        autre = _campagne(db)
        etranger = next(iter(autre.ctx.journals.list(autre.campagne.id)))
        lignes = len(autre.ctx.journals.list_lines(etranger.id))
        with pytest.raises(NotFoundError):
            site.supprimer_ids([etranger.id])
        intact = next(
            j for j in autre.ctx.journals.list(autre.campagne.id)
            if j.id == etranger.id
        )
        assert intact.status is etranger.status
        assert len(autre.ctx.journals.list_lines(etranger.id)) == lignes > 0

    def test_le_depot_lui_meme_ne_sort_pas_de_la_campagne(self, site, db):
        """La garde du service ne doit pas être la seule : le dépôt filtre aussi."""
        autre = _campagne(db)
        etranger = next(iter(autre.ctx.journals.list(autre.campagne.id)))
        lignes = len(autre.ctx.journals.list_lines(etranger.id))
        assert site.ctx.journals.reset_journals(
            site.campagne.id, [etranger.id], actor="demo"
        ) == 0
        intact = next(
            j for j in autre.ctx.journals.list(autre.campagne.id)
            if j.id == etranger.id
        )
        assert intact.status is etranger.status
        assert len(autre.ctx.journals.list_lines(etranger.id)) == lignes > 0

    def test_un_journal_scelle(self, site):
        site.ctx.journals.seal(site.campagne.id, [("MAG", "A01")], actor="demo")
        with pytest.raises(ConflictError):
            site.supprimer("MAG / A01", "MAG / A02")
        # Ni le scellé, ni son voisin de lot : tout ou rien.
        assert site.journaux()["MAG / A02"].status is JournalStatus.POSTED
        assert site.ctx.journals.list_lines(site.journaux()["MAG / A02"].id)

    def test_une_campagne_en_analyse(self, site):
        site.campagne = site.campagnes.transition(
            site.campagne.id, CampaignStatus.ANALYSIS
        )
        with pytest.raises(FrozenError):
            site.supprimer("MAG / A01")
        assert site.journaux()["MAG / A01"].status is JournalStatus.POSTED

    def test_une_selection_vide_ne_fait_rien(self, site):
        assert site.supprimer_ids([]) == {"deleted": 0, "linesRemoved": 0}
