"""Un comptage importé l'emporte sur un forçage au stock ERP.

Forcer un emplacement au stock ERP, c'est reprendre le chiffre de l'ERP **faute
de comptage**. Si un journal de comptage arrive ensuite pour cet emplacement, le
comptage existe, et c'est lui qui doit faire foi.

Ce n'était pas le cas. Le forçage écrit le stock ERP comme valeur *manuelle*, et
une valeur manuelle prime sur une valeur importée : l'import rangeait donc le
comptage à côté, gardait le chiffre de l'ERP, et passait le journal à « posté ».
On lisait un journal posté dont l'écart était nul — par forçage, sans que rien
ne le dise plus.

Le scénario est rejoué sur le jeu de données simple : MAG / A01 porte S-101
(400), S-102 (1 200) et S-107 (50) au stock ERP ; le journal CPT-MAG-01 y compte
400, 1 180 et 40.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.early_count_db import disposable_database

from inventory.domain.enums import CampaignStatus, DataSource, JournalStatus

pytestmark = pytest.mark.postgres

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "jeu-simple"
JOURNAL = "03a-journal-CPT-MAG-01.csv"
ENTETE = (
    "Journal ERP;Date de comptage;Entrepôt;Emplacement;Numéro d'article;"
    "Stock ERP;Quantité comptée;Unité;Est posté ERP;Type de journal"
)


@pytest.fixture(scope="module")
def db():
    with disposable_database("inventaire_forcage_import") as database:
        yield database


@pytest.fixture
def site(db):
    """Une campagne en comptage, stock ERP gelé, MAG / A01 forcé au stock ERP."""
    from inventory.config import get_settings
    from inventory.services.campaign_service import CampaignService
    from inventory.services.context import ServiceContext
    from inventory.services.counting_service import CountingService
    from inventory.services.import_service import ImportService

    ctx = ServiceContext(actor="demo", db=db, settings=get_settings())
    campagnes = CampaignService(ctx)
    imports = ImportService(ctx)
    imports.batches.archive = lambda *a, **k: None

    campagne = campagnes.create(
        code=f"FOR-{uuid.uuid4().hex[:8]}", label="Forçage",
        count_date=dt.date(2026, 12, 4),
    )

    def fichier(importeur, nom: str):
        return importeur(
            campagne, mode="file",
            payload=(FIXTURES / nom).read_bytes(), filename=nom,
        )

    fichier(imports.import_items, "01-articles.csv")
    campagne = campagnes.transition(campagne.id, CampaignStatus.COUNTING)
    fichier(imports.import_book_stock, "02-stock-erp.csv")
    campagne = imports.freeze_book_stock(campagne)

    comptage = CountingService(ctx)
    a01 = next(j for j in ctx.journals.list(campagne.id) if j.location_id == "A01")
    comptage.set_status(campagne, [a01.id], JournalStatus.BOOK_ENFORCED)

    def importer(texte: str | None = None):
        """Le journal du jeu, ou un fichier écrit pour le cas."""
        if texte is None:
            return fichier(imports.import_journal_lines, JOURNAL)
        return imports.import_journal_lines(
            campagne, mode="file", payload=texte.encode("utf-8"),
            filename="journal.csv",
        )

    def compte(emplacement: str = "A01") -> dict[str, Decimal]:
        return {
            r["item_number"]: r["qty"]
            for r in ctx.journals.counted_quantities(campagne.id)
            if r["location_id"] == emplacement
        }

    def journal():
        return next(j for j in ctx.journals.list(campagne.id) if j.id == a01.id)

    return SimpleNamespace(
        ctx=ctx, campagne=campagne, comptage=comptage, a01=a01,
        importer=importer, compte=compte, journal=journal,
    )


def _lignes(*lignes: str) -> str:
    return "\n".join((ENTETE, *lignes)) + "\n"


class TestAvantLImport:
    def test_le_forcage_rend_le_stock_erp(self, site):
        """Le point de départ — sans lui, la suite ne prouverait rien."""
        assert site.journal().status is JournalStatus.BOOK_ENFORCED
        assert site.compte() == {
            "S-101": Decimal("400"), "S-102": Decimal("1200"), "S-107": Decimal("50"),
        }


class TestLeComptageLEmporte:
    def test_les_quantites_comptees_remplacent_les_quantites_forcees(self, site):
        site.importer()
        assert site.compte() == {
            "S-101": Decimal("400"), "S-102": Decimal("1180"), "S-107": Decimal("40"),
        }

    def test_il_ne_reste_aucune_ligne_forcee(self, site):
        site.importer()
        lignes = site.ctx.journals.list_lines(site.a01.id)
        assert {l.item_number for l in lignes} == {"S-101", "S-102", "S-107"}
        assert all(l.qty_manual is None for l in lignes)
        assert all(l.source is DataSource.ERP_IMPORT for l in lignes)

    def test_un_journal_poste_dans_l_erp_devient_poste(self, site):
        site.importer()
        assert site.journal().status is JournalStatus.POSTED
        assert site.journal().posted_at is not None

    def test_un_journal_non_poste_redevient_en_cours(self, site):
        """Et sa date de postage — celle du forçage — ne lui reste pas."""
        site.importer(_lignes(
            "CPT-X;2026-12-04;MAG;A01;S-101;400;390;PCE;Non;INVV",
        ))
        assert site.journal().status is JournalStatus.IN_PROGRESS
        assert site.journal().posted_at is None
        assert site.compte() == {"S-101": Decimal("390")}

    def test_un_article_absent_du_fichier_n_est_plus_compte(self, site):
        """Le fichier **est** le comptage : ce qu'il ne rapporte pas n'a pas été vu.

        Garder la quantité forcée pour les articles manquants ferait un journal
        à moitié compté, à moitié recopié de l'ERP, sans moyen de les distinguer.
        """
        site.importer(_lignes(
            "CPT-X;2026-12-04;MAG;A01;S-101;400;400;PCE;Oui;INVV",
        ))
        assert site.compte() == {"S-101": Decimal("400")}


class TestIlLeDit:
    def test_le_rapport_annonce_la_levee_du_forcage(self, site):
        rapport = site.importer()
        messages = [w.message for w in rapport.warnings]
        assert any(
            "MAG / A01" in m and "forçage est levé" in m for m in messages
        ), messages

    def test_et_n_annonce_pas_que_la_valeur_forcee_est_conservee(self, site):
        """L'ancien avertissement — désormais faux — ne doit plus sortir."""
        rapport = site.importer()
        assert not any("est conservée" in w.message for w in rapport.warnings)

    def test_la_piste_d_audit_le_garde(self, site):
        site.importer()
        [evenement] = [
            e for e in site.ctx.audit.list(site.campagne.id)
            if e.entity_type == "count_journal" and "Import de" in e.summary
        ]
        assert "forçage au stock ERP levé sur 1 journal" in evenement.summary
        assert evenement.after["bookEnforcementLifted"] == [site.a01.id]


class TestCeQuiNeBougePas:
    def test_un_emplacement_force_absent_du_fichier_reste_force(self, site):
        site.importer(_lignes(
            "CPT-X;2026-12-04;MAG;A02;S-103;150;150;KG;Oui;INVV",
        ))
        assert site.journal().status is JournalStatus.BOOK_ENFORCED
        assert site.compte() == {
            "S-101": Decimal("400"), "S-102": Decimal("1200"), "S-107": Decimal("50"),
        }
        lignes = site.ctx.journals.list_lines(site.a01.id)
        assert len(lignes) == 3
        assert all(l.source is DataSource.SYSTEM for l in lignes)

    def test_un_import_sans_forcage_n_annonce_rien(self, site):
        rapport = site.importer(_lignes(
            "CPT-X;2026-12-04;MAG;A02;S-103;150;150;KG;Oui;INVV",
        ))
        assert not any("forçage" in w.message for w in rapport.warnings)

    def test_une_correction_manuelle_faite_apres_le_forcage_survit(self, site):
        """Une décision humaine n'est effacée par aucun import.

        Seules les lignes que le forçage a écrites partent. Celle qu'un
        gestionnaire a corrigée depuis reste, prime sur le fichier, et le
        rapport le signale comme pour toute correction manuelle.
        """
        ligne = next(
            l for l in site.ctx.journals.list_lines(site.a01.id)
            if l.item_number == "S-107"
        )
        site.comptage.upsert_line(
            site.campagne, site.a01.id, line_id=ligne.id,
            item_number="S-107", qty=Decimal("45"),
        )

        rapport = site.importer()

        assert site.compte() == {
            "S-101": Decimal("400"), "S-102": Decimal("1180"), "S-107": Decimal("45"),
        }
        assert any(
            "S-107" in w.message and "est conservée" in w.message
            for w in rapport.warnings
        )

    def test_un_second_import_ne_change_plus_rien(self, site):
        site.importer()
        rapport = site.importer()
        assert site.compte() == {
            "S-101": Decimal("400"), "S-102": Decimal("1180"), "S-107": Decimal("40"),
        }
        assert not any("forçage" in w.message for w in rapport.warnings)


class TestLaLeveeNeToucheQueLeForcage:
    """Au niveau du dépôt : la garde ne repose pas sur la bonne foi de l'appelant."""

    def test_un_journal_qui_n_est_pas_force_garde_ses_lignes(self, site):
        """Des lignes ``SYSTEM`` existent ailleurs que sous un forçage.

        Le journal est ramené « en cours » sans toucher à ses lignes : la levée
        n'a alors rien à lever, et ne doit rien retirer.
        """
        ctx = site.ctx
        ctx.journals.set_status(
            site.campagne.id, [site.a01.id], JournalStatus.IN_PROGRESS, actor="demo"
        )
        retirees = ctx.journals.lift_book_enforcement(
            site.campagne.id, [site.a01.id], actor="demo"
        )
        assert retirees == 0
        assert len(ctx.journals.list_lines(site.a01.id)) == 3

    def test_elle_ne_sort_pas_de_la_campagne(self, site):
        retirees = site.ctx.journals.lift_book_enforcement(
            str(uuid.uuid4()), [site.a01.id], actor="demo"
        )
        assert retirees == 0
        assert site.journal().status is JournalStatus.BOOK_ENFORCED
        assert site.journal().posted_at is not None

    def test_elle_rend_le_nombre_de_lignes_retirees(self, site):
        assert site.ctx.journals.lift_book_enforcement(
            site.campagne.id, [site.a01.id], actor="demo"
        ) == 3
