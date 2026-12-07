"""Supprimer les journaux de comptage sélectionnés.

Un journal arrivé par erreur — mauvais fichier, mauvais emplacement, même
journal ERP chargé sous deux clés — restait dans la liste, comptait dans
l'avancement et dans les écarts. La seule façon de s'en débarrasser était de
désactiver son emplacement, ce qui est une autre décision : « cet emplacement
n'est pas à compter », et non « ce comptage n'a pas eu lieu ».

Ce que ces contrôles fixent :

* les journaux choisis partent avec leurs lignes, et eux seuls ;
* l'emplacement reste dans le périmètre, sans journal — un import lui en recrée
  un ;
* la piste d'audit garde ce qui est parti ;
* un journal scellé, un journal d'une autre campagne, une campagne en analyse :
  refusés, et rien n'est supprimé.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from inventory.domain.enums import CampaignStatus, LocationStatus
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


class TestLesJournauxChoisisPartent:
    def test_avec_leurs_lignes(self, site):
        lignes = len(site.ctx.journals.list_lines(site.journaux()["MAG / A01"].id))
        assert lignes == 3

        rendu = site.supprimer("MAG / A01")

        assert rendu == {"deleted": 1, "linesRemoved": 3}
        assert "MAG / A01" not in site.journaux()

    def test_plusieurs_d_un_coup(self, site):
        rendu = site.supprimer("MAG / A01", "MAG / A02")
        assert rendu["deleted"] == 2
        assert not {"MAG / A01", "MAG / A02"} & set(site.journaux())

    def test_les_autres_ne_bougent_pas(self, site):
        avant = {
            cle: len(site.ctx.journals.list_lines(j.id))
            for cle, j in site.journaux().items() if cle != "MAG / A01"
        }
        site.supprimer("MAG / A01")
        apres = {
            cle: len(site.ctx.journals.list_lines(j.id))
            for cle, j in site.journaux().items()
        }
        assert apres == avant

    def test_un_identifiant_cite_deux_fois_ne_compte_qu_une(self, site):
        jid = site.journaux()["MAG / A01"].id
        assert site.supprimer_ids([jid, jid]) == {"deleted": 1, "linesRemoved": 3}

    def test_leur_comptage_sort_des_ecarts(self, site):
        assert site.comptes()[("S-102", "MAG", "A01")] == Decimal("1180")
        site.supprimer("MAG / A01")
        # Le stock ERP y est toujours ; plus rien n'y est compté.
        assert site.comptes()[("S-102", "MAG", "A01")] == Decimal("0")


class TestLEmplacementReste:
    def test_dans_le_perimetre_sans_journal(self, site):
        site.supprimer("MAG / A01")
        assert site.emplacements()["MAG / A01"] == {
            "status": LocationStatus.ACTIVE, "journal": False,
        }

    def test_un_nouvel_import_lui_recree_un_journal(self, site):
        site.supprimer("MAG / A01")
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        assert "MAG / A01" in site.journaux()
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
        assert "3 ligne(s)" in evenement.summary


class TestCeQuiEstRefuse:
    def test_un_journal_inconnu_et_rien_ne_part(self, site):
        """Tout ou rien : un identifiant faux n'emporte pas les vrais avec lui."""
        valide = site.journaux()["MAG / A01"].id
        with pytest.raises(NotFoundError):
            site.supprimer_ids([valide, str(uuid.uuid4())])
        assert "MAG / A01" in site.journaux()

    def test_le_journal_d_une_autre_campagne(self, site, db):
        """La permission porte sur la campagne de l'URL ; l'identifiant, non."""
        autre = _campagne(db)
        etranger = next(iter(autre.ctx.journals.list(autre.campagne.id)))
        with pytest.raises(NotFoundError):
            site.supprimer_ids([etranger.id])
        assert etranger.id in {
            j.id for j in autre.ctx.journals.list(autre.campagne.id)
        }

    def test_le_depot_lui_meme_ne_sort_pas_de_la_campagne(self, site, db):
        """La garde du service ne doit pas être la seule : le dépôt filtre aussi."""
        autre = _campagne(db)
        etranger = next(iter(autre.ctx.journals.list(autre.campagne.id)))
        assert site.ctx.journals.delete_journals(
            site.campagne.id, [etranger.id]
        ) == 0
        assert etranger.id in {
            j.id for j in autre.ctx.journals.list(autre.campagne.id)
        }

    def test_un_journal_scelle(self, site):
        site.ctx.journals.seal(site.campagne.id, [("MAG", "A01")], actor="demo")
        with pytest.raises(ConflictError):
            site.supprimer("MAG / A01", "MAG / A02")
        assert {"MAG / A01", "MAG / A02"} <= set(site.journaux())

    def test_une_campagne_en_analyse(self, site):
        site.campagne = site.campagnes.transition(
            site.campagne.id, CampaignStatus.ANALYSIS
        )
        with pytest.raises(FrozenError):
            site.supprimer("MAG / A01")
        assert "MAG / A01" in site.journaux()

    def test_une_selection_vide_ne_fait_rien(self, site):
        assert site.supprimer_ids([]) == {"deleted": 0, "linesRemoved": 0}
