"""Un assemblage compté en WIP sans nomenclature ne bloque plus la consolidation.

Il la bloquait. La règle venait d'un défaut mesuré dans le classeur d'origine :
une jointure interne y faisait disparaître la quantité de quatre assemblages,
sans une ligne ni un message. Bloquer était une façon de ne plus jamais le
faire en silence.

Mais les nomenclatures sont gelées pendant le comptage : le jour J, quatre
assemblages sans structure arrêtaient le journal de tout B06VRAC / GENERIQUE.
Ce qui était à éviter n'était pas l'absence de la quantité, c'était son silence.
Le constat devient donc un avertissement — et il doit dire à lui seul ce qui
reste hors du journal.

Ce que ces contrôles fixent :

* la consolidation passe, et la quantité de l'assemblage n'entre nulle part ;
* le constat porte l'article, la quantité et les zones ;
* les **autres** points bloquants le restent ;
* la liste « WIP sans nomenclature » lit les nomenclatures comme l'éclatement
  — elle en omettait, et le blocage n'avait alors aucune issue à l'écran ;
* reclasser en « WIP assemblé » reste le moyen de compter l'assemblage.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.test_domain_consolidation import ITEMS, item, zone_counts

from inventory.domain.bom import BomIndex
from inventory.domain.consolidation import ConsolidationInput, consolidate_generic
from inventory.domain.enums import ControlSeverity, CountSection, ItemType
from inventory.domain.models import BomLink

ARTICLES = {
    **ITEMS,
    "SF-NU": item("SF-NU", ItemType.SEMI_FINISHED, std_price="200"),
}
NOMENCLATURES = BomIndex([
    BomLink(campaign_id="c", parent_item="MEL", child_item="STATOR", qty_per="1"),
    BomLink(campaign_id="c", parent_item="MEL", child_item="VIS", qty_per="8"),
])


def consolider(*zones, bom: BomIndex = NOMENCLATURES):
    return consolidate_generic(
        ConsolidationInput(
            campaign_id="c", zones=list(zones), items=ARTICLES, bom=bom,
        )
    )


def _constats(result, code: str = "WIP_WITHOUT_BOM"):
    return [f for f in result.findings if f.code == code]


class TestLaConsolidationPasse:
    def test_le_constat_est_un_avertissement(self):
        result = consolider(zone_counts(rows_1=[("SF-NU", CountSection.WIP, 6)]))
        [constat] = _constats(result)
        assert constat.severity is ControlSeverity.WARNING
        assert result.blocking == []

    def test_les_autres_lignes_sont_consolidees(self):
        result = consolider(zone_counts(rows_1=[
            ("SF-NU", CountSection.WIP, 6),
            ("VIS", CountSection.LINE_SIDE, 100),
            ("MEL", CountSection.WIP, 2),
        ]))
        assert {l.item_number: l.qty for l in result.lines} == {
            "STATOR": Decimal("2"), "VIS": Decimal("116"),
        }

    def test_sa_quantite_n_entre_nulle_part(self):
        """Ni sous son nom, ni sous celui d'un composant qu'on lui inventerait."""
        result = consolider(zone_counts(rows_1=[("SF-NU", CountSection.WIP, 6)]))
        assert result.lines == []
        assert result.breakdown == []


class TestLeConstatDitCeQuiResteHorsDuJournal:
    def test_il_porte_la_quantite_et_la_zone(self):
        result = consolider(
            zone_counts(code="STATOR M3.1", rows_1=[("SF-NU", CountSection.WIP, 6)])
        )
        [constat] = _constats(result)
        assert constat.item_number == "SF-NU"
        assert Decimal(constat.context["qty"]) == Decimal("6")
        assert constat.context["zone"] == "STATOR M3.1"

    def test_la_quantite_est_celle_de_toutes_les_zones(self):
        result = consolider(
            zone_counts(code="Z-B", rows_1=[("SF-NU", CountSection.WIP, 6)]),
            zone_counts(code="Z-A", rows_1=[("SF-NU", CountSection.WIP, 4)]),
        )
        [constat] = _constats(result)
        assert Decimal(constat.context["qty"]) == Decimal("10")
        assert constat.context["zone"] == "Z-A, Z-B"

    def test_le_message_ne_promet_plus_une_perte_a_venir(self):
        """« Serait perdue » décrivait un blocage ; elle **est** écartée."""
        result = consolider(zone_counts(rows_1=[("SF-NU", CountSection.WIP, 6)]))
        [constat] = _constats(result)
        assert "écartée du journal" in constat.message
        assert "6" in constat.message and "Z1" in constat.message
        assert "serait perdue" not in constat.message

    def test_il_garde_le_remede(self):
        result = consolider(zone_counts(rows_1=[("SF-NU", CountSection.WIP, 6)]))
        [constat] = _constats(result)
        assert constat.context["remedy"] == "reclassify_wip_ok"
        assert "WIP assemblé" in constat.message

    def test_un_constat_par_assemblage(self):
        autres = {**ARTICLES, "SF-B": item("SF-B", ItemType.SEMI_FINISHED)}
        result = consolidate_generic(ConsolidationInput(
            campaign_id="c", items=autres, bom=NOMENCLATURES,
            zones=[zone_counts(rows_1=[
                ("SF-NU", CountSection.WIP, 6), ("SF-B", CountSection.WIP, 1),
            ])],
        ))
        assert [f.item_number for f in _constats(result)] == ["SF-B", "SF-NU"]

    def test_reclasse_en_wip_assemble_il_est_compte_tel_quel(self):
        result = consolider(zone_counts(rows_1=[("SF-NU", CountSection.WIP_OK, 6)]))
        assert {l.item_number: l.qty for l in result.lines} == {"SF-NU": Decimal("6")}
        assert _constats(result) == []


class TestLesAutresPointsBloquantsLeRestent:
    def test_un_ecart_entre_les_deux_comptages(self):
        result = consolider(zone_counts(
            rows_1=[("VIS", CountSection.LINE_SIDE, 100)],
            rows_2=[("VIS", CountSection.LINE_SIDE, 90)],
        ))
        assert [f.code for f in result.blocking] == ["ARBITRATION_PENDING"]

    def test_une_nomenclature_qui_boucle(self):
        # Une boucle ne se rencontre qu'en traversant des niveaux fantômes :
        # c'est eux que l'éclatement descend.
        boucle = BomIndex(
            [
                BomLink(campaign_id="c", parent_item="MEL", child_item="STATOR",
                        qty_per="1"),
                BomLink(campaign_id="c", parent_item="STATOR", child_item="MEL",
                        qty_per="1"),
            ],
            is_phantom=lambda _item: True,
        )
        result = consolider(
            zone_counts(rows_1=[("MEL", CountSection.WIP, 1)]), bom=boucle
        )
        assert [f.code for f in result.blocking] == ["BOM_CYCLE"]

    def test_la_liste_des_points_bloquants_est_fixee(self):
        """Lever un blocage est une décision : elle se relit ici.

        Le contrôle lit le source, parce qu'un troisième constat rétrogradé
        « au passage » ne ferait échouer aucun test de comportement — il
        laisserait simplement passer une consolidation de plus.
        """
        source = Path("app/inventory/domain/consolidation.py").read_text("utf-8")
        bloquants = set(re.findall(
            r'code="([A-Z_]+)",\s*severity=ControlSeverity\.BLOCKER', source
        ))
        assert bloquants == {"ARBITRATION_PENDING", "BOM_CYCLE"}


# --------------------------------------------------------------------------- #
# De bout en bout : la base, les services, le journal
# --------------------------------------------------------------------------- #

ARTICLES_CSV = """\
Numéro d'article;Nom du produit;Type produit;Catégorie;Programme;Unité;Prix standard (€);Exclusion
P-1;Vis;Composant;;;PCE;1,00;
P-EXC;Graisse;Composant;;;PCE;1,00;BOM
SF-OK;Stator;Semi-fini;;;PCE;50,00;
SF-NU;Sous-ensemble sans structure;Semi-fini;;;PCE;60,00;
SF-EXC;Sous-ensemble dont le composant est ignoré;Semi-fini;;;PCE;70,00;
"""
NOMENCLATURES_CSV = """\
Assemblage (parent);Désignation assemblage;Composant (enfant);Quantité par assemblage;Unité;Statut
SF-OK;Stator;P-1;4;PCE;Actif
SF-EXC;Sous-ensemble;P-EXC;2;PCE;Actif
"""
EMPLACEMENTS_CSV = """\
Entrepôt;Emplacement;Zone logistique;Type;Statut
B06VRAC;GENERIQUE;GENERIQUE;Vrac;Actif
"""
FEUILLES_CSV = """\
Feuille;Numéro d'article;Section;Unité de comptage
ZONE-1;P-1;Bord de ligne;PCE
ZONE-1;SF-OK;WIP (à éclater);PCE
ZONE-1;SF-NU;WIP (à éclater);PCE
ZONE-1;SF-EXC;WIP (à éclater);PCE
"""
STOCK_CSV = """\
Numéro d'article;Entrepôt;Emplacement;Stock physique;Unité;Coût unitaire (€)
P-1;B06VRAC;GENERIQUE;20;PCE;1,00
"""
COMPTE = {"P-1": "10", "SF-OK": "3", "SF-NU": "6", "SF-EXC": "5"}


@pytest.fixture(scope="module")
def db():
    from tests.early_count_db import disposable_database

    with disposable_database("inventaire_wip_sans_bom") as database:
        yield database


@pytest.fixture
def site(db):
    """Une zone comptée et terminée : un WIP éclatable, deux qui ne le sont pas."""
    from tests.early_count_db import make_campaign

    from inventory.config import get_settings
    from inventory.domain.enums import CampaignStatus
    from inventory.domain.models import Campaign, LocationKey
    from inventory.services.consolidation_service import ConsolidationService
    from inventory.services.context import ServiceContext
    from inventory.services.generic_service import GenericService
    from inventory.services.import_service import ImportService
    from inventory.services.zone_service import ZoneService

    campaign_id = make_campaign(db, f"WIP-{uuid.uuid4().hex[:8]}")
    campagne = Campaign(
        id=campaign_id, code="WIP-TEST", label="WIP sans nomenclature",
        count_date=dt.date(2026, 12, 4), status=CampaignStatus.PREPARATION,
        created_by="test", created_at=dt.datetime(2026, 12, 1, tzinfo=dt.UTC),
    )
    ctx = ServiceContext(actor="test", db=db, settings=get_settings())
    imports = ImportService(ctx)
    imports.batches.archive = lambda *a, **k: None

    def charger(importeur, texte: str, nom: str) -> None:
        rapport = importeur(
            campagne, mode="file", payload=texte.encode("utf-8"), filename=nom
        )
        assert not rapport.errors, f"{nom} : {rapport.errors[:3]}"

    charger(imports.import_items, ARTICLES_CSV, "articles.csv")
    charger(imports.import_boms, NOMENCLATURES_CSV, "nomenclatures.csv")
    charger(imports.import_locations, EMPLACEMENTS_CSV, "emplacements.csv")
    ctx.forget_progress(campaign_id)
    # Un seul comptage : rien à arbitrer, la zone se termine dès sa saisie.
    ZoneService(ctx).create_zone(campagne, code="ZONE-1", passes=1)
    charger(imports.import_count_sheets, FEUILLES_CSV, "feuilles.csv")

    with db.transaction() as conn:
        conn.execute(
            "UPDATE campaign SET status = 'COUNTING' WHERE id = %s", (campaign_id,)
        )
    campagne = campagne.model_copy(update={"status": CampaignStatus.COUNTING})
    ctx.forget_progress(campaign_id)

    # La saisie d'un comptage exige une référence à laquelle le comparer.
    charger(imports.import_book_stock, STOCK_CSV, "stock.csv")
    campagne = imports.freeze_book_stock(campagne)
    ctx.forget_progress(campaign_id)

    cle = LocationKey(warehouse_id="B06VRAC", location_id="GENERIQUE")
    if not any(j.key == cle for j in ctx.journals.list(campaign_id)):
        ctx.journals.ensure_journals(campaign_id, [cle], actor="test")

    generique = GenericService(ctx)
    [zone] = ctx.sheets.list_zones(campaign_id)
    for feuille in ctx.sheets.list_sheets(campaign_id):
        generique.upsert_sheet_lines(campagne, feuille.id, [
            {"id": l.id, "item_number": l.item_number, "section": str(l.section),
             "unit": l.unit, "qty": COMPTE[l.item_number]}
            for l in ctx.sheets.list_sheet_lines(feuille.id)
        ])
    generique.set_zone_closed(campagne, zone.id, closed=True)

    def journal():
        j = next(j for j in ctx.journals.list(campaign_id) if j.key == cle)
        return {
            l.item_number: l.qty_manual for l in ctx.journals.list_lines(j.id)
        }

    return SimpleNamespace(
        ctx=ctx, campagne=campagne, service=ConsolidationService(ctx),
        journal=journal,
    )


@pytest.mark.postgres
class TestLeJournalSeConsolide:
    def test_l_apercu_n_annonce_aucun_point_bloquant(self, site):
        result = site.service.consolidate(site.campagne, preview=True)
        assert result.blocking == []
        assert {f.item_number for f in _constats(result)} == {"SF-NU", "SF-EXC"}

    def test_la_consolidation_alimente_le_journal(self, site):
        """Le geste que les quatre points bloquants de la capture empêchaient."""
        rendu = site.service.consolidate_and_save(site.campagne)
        assert rendu["lines"] == 1
        # 10 en bord de ligne, plus 3 stators éclatés à 4 vis chacun.
        assert site.journal() == {"P-1": Decimal("22")}

    def test_les_assemblages_ecartes_ne_sont_pas_au_journal(self, site):
        site.service.consolidate_and_save(site.campagne)
        assert not {"SF-NU", "SF-EXC"} & set(site.journal())

    def test_la_piste_d_audit_dit_ce_qui_a_ete_laisse_hors_du_journal(self, site):
        site.service.consolidate_and_save(site.campagne)
        [evenement] = [
            e for e in site.ctx.audit.list(site.campagne.id)
            if e.entity_type == "consolidation_run"
        ]
        ecartes = evenement.after["wipWithoutBom"]
        assert {k: Decimal(v) for k, v in ecartes.items()} == {
            "SF-NU": Decimal("6"), "SF-EXC": Decimal("5"),
        }

    def test_le_calcul_enregistre_garde_les_constats(self, site):
        """Ce qu'on relit après coup, sans rejouer la consolidation."""
        rendu = site.service.consolidate_and_save(site.campagne)
        codes = [f["code"] for f in rendu["findings"]]
        assert codes.count("WIP_WITHOUT_BOM") == 2


@pytest.mark.postgres
class TestLaListeLitLesNomenclaturesCommeLEclatement:
    def test_elle_porte_l_assemblage_sans_aucune_structure(self, site):
        lignes = site.service.wip_without_bom(site.campagne)
        assert "SF-NU" in {l["itemNumber"] for l in lignes}

    def test_et_celui_dont_tous_les_composants_sont_ignores(self, site):
        """Le défaut d'origine : inéclatable pour le calcul, absent de la liste.

        L'éclatement écarte les articles « ignorés en nomenclature » ; la liste
        lisait les liens bruts. Le calcul bloquait donc sur un assemblage que
        l'écran ne proposait jamais de reclasser.
        """
        lignes = site.service.wip_without_bom(site.campagne)
        assert "SF-EXC" in {l["itemNumber"] for l in lignes}

    def test_elle_et_le_calcul_nomment_les_memes_assemblages(self, site):
        result = site.service.consolidate(site.campagne, preview=True)
        lignes = site.service.wip_without_bom(site.campagne)
        assert {l["itemNumber"] for l in lignes} == {
            f.item_number for f in _constats(result)
        }

    def test_elle_n_annonce_pas_le_wip_eclatable(self, site):
        lignes = site.service.wip_without_bom(site.campagne)
        assert "SF-OK" not in {l["itemNumber"] for l in lignes}


@pytest.mark.postgres
class TestReclasserFaitEntrerLaQuantiteAuJournal:
    def test_compte_tel_quel_apres_reclassement(self, site):
        lignes = site.service.wip_without_bom(site.campagne)
        site.service.reclassify_wip(
            site.campagne, [l["lineId"] for l in lignes],
            section=CountSection.WIP_OK,
        )
        site.service.consolidate_and_save(site.campagne)
        assert site.journal() == {
            "P-1": Decimal("22"), "SF-NU": Decimal("6"), "SF-EXC": Decimal("5"),
        }
        assert site.service.wip_without_bom(site.campagne) == []


# --------------------------------------------------------------------------- #
# Pourquoi un assemblage ne s'éclate pas, et ce qui se passe quand on corrige
# --------------------------------------------------------------------------- #


class TestPourquoiIlNeSEclatePas:
    """« Sans nomenclature » recouvrait quatre situations.

    Une seule se corrige en chargeant un fichier. Charger la structure qui
    manque et retrouver le même avertissement — parce que le lien est arrivé
    désactivé, ou que son seul composant est ignoré — laissait croire que le
    chargement n'avait rien fait.
    """

    @staticmethod
    def _lien(parent: str, enfant: str, *, actif: bool = True) -> BomLink:
        return BomLink(
            campaign_id="c", parent_item=parent, child_item=enfant, qty_per="1",
            active=actif,
        )

    def test_aucun_lien(self):
        from inventory.domain.bom import unexplodable_reason

        assert unexplodable_reason("SF-NU", [self._lien("AUTRE", "VIS")]) == "NO_LINK"

    def test_tous_les_liens_desactives(self):
        from inventory.domain.bom import unexplodable_reason

        liens = [self._lien("SF-NU", "VIS", actif=False)]
        assert unexplodable_reason("SF-NU", liens) == "ALL_RETIRED"

    def test_tous_les_composants_ignores(self):
        from inventory.domain.bom import unexplodable_reason

        liens = [self._lien("SF-NU", "VIS"), self._lien("SF-NU", "COLLE")]
        assert unexplodable_reason(
            "SF-NU", liens, excluded={"VIS", "COLLE"}
        ) == "ALL_CHILDREN_EXCLUDED"

    def test_l_article_lui_meme_ignore(self):
        from inventory.domain.bom import unexplodable_reason

        liens = [self._lien("SF-NU", "VIS")]
        assert unexplodable_reason(
            "SF-NU", liens, excluded={"SF-NU"}
        ) == "PARENT_EXCLUDED"

    def test_un_lien_actif_vers_un_composant_ignore_et_un_lien_retire(self):
        """Le seul lien actif mène à un composant ignoré ; l'autre est retiré."""
        from inventory.domain.bom import unexplodable_reason

        liens = [self._lien("SF-NU", "VIS"), self._lien("SF-NU", "COLLE", actif=False)]
        assert unexplodable_reason(
            "SF-NU", liens, excluded={"VIS"}
        ) == "ALL_CHILDREN_EXCLUDED"

    def test_chaque_raison_a_sa_phrase(self):
        from inventory.domain.bom import UNEXPLODABLE_REASONS

        assert set(UNEXPLODABLE_REASONS) == {
            "NO_LINK", "PARENT_EXCLUDED", "ALL_RETIRED", "ALL_CHILDREN_EXCLUDED",
            "NO_USABLE_LINK",
        }
        assert all(phrase.strip() for phrase in UNEXPLODABLE_REASONS.values())

    def test_la_raison_et_l_index_sont_d_accord(self):
        """Ce que la raison déclare inéclatable, l'index ne l'éclate pas — et
        ce que l'index éclate n'a pas de raison de ne pas l'être."""
        liens = [
            self._lien("A", "VIS"),
            self._lien("B", "VIS", actif=False),
            self._lien("C", "COLLE"),
        ]
        index = BomIndex(liens, excluded_children={"COLLE"})
        assert index.has_bom("A")
        assert not index.has_bom("B") and not index.has_bom("C")


@pytest.mark.postgres
class TestLaListeDitPourquoi:
    def test_chaque_ligne_porte_sa_raison(self, site):
        raisons = {
            l["itemNumber"]: l["reason"]
            for l in site.service.wip_without_bom(site.campagne)
        }
        assert raisons == {"SF-NU": "NO_LINK", "SF-EXC": "ALL_CHILDREN_EXCLUDED"}

    def test_et_la_phrase_qui_va_avec(self, site):
        for ligne in site.service.wip_without_bom(site.campagne):
            assert ligne["reasonLabel"].strip()
        phrases = {
            l["itemNumber"]: l["reasonLabel"]
            for l in site.service.wip_without_bom(site.campagne)
        }
        assert "Aucune nomenclature" in phrases["SF-NU"]
        assert "ignorés" in phrases["SF-EXC"]


NOMENCLATURE_MANQUANTE_CSV = """\
Assemblage (parent);Désignation assemblage;Composant (enfant);Quantité par assemblage;Unité;Statut
SF-NU;Sous-ensemble sans structure;P-1;3;PCE;Actif
"""
NOMENCLATURE_DESACTIVEE_CSV = """\
Assemblage (parent);Désignation assemblage;Composant (enfant);Quantité par assemblage;Unité;Statut
SF-NU;Sous-ensemble sans structure;P-1;3;PCE;Inactif
"""


@pytest.mark.postgres
class TestChargerLaNomenclatureManquanteEnComptage:
    """Le geste demandé : la structure manquait, on la charge pendant le
    comptage, et l'assemblage s'éclate dans le journal consolidé."""

    def _charger(self, site, texte: str) -> None:
        from inventory.services.import_service import ImportService

        imports = ImportService(site.ctx)
        imports.batches.archive = lambda *a, **k: None
        rapport = imports.import_boms(
            site.campagne, mode="file", payload=texte.encode("utf-8"),
            filename="nomenclature.csv",
        )
        assert not rapport.errors, rapport.errors[:3]

    def test_l_import_est_accepte_en_phase_de_comptage(self, site):
        from inventory.domain.enums import CampaignStatus

        assert site.campagne.status is CampaignStatus.COUNTING
        self._charger(site, NOMENCLATURE_MANQUANTE_CSV)

    def test_l_avertissement_disparait_pour_cet_assemblage(self, site):
        self._charger(site, NOMENCLATURE_MANQUANTE_CSV)

        restants = {l["itemNumber"] for l in site.service.wip_without_bom(site.campagne)}
        assert "SF-NU" not in restants
        result = site.service.consolidate(site.campagne, preview=True)
        assert "SF-NU" not in {f.item_number for f in _constats(result)}

    def test_il_s_eclate_dans_le_journal_consolide(self, site):
        """6 SF-NU comptés, 3 vis chacun : 18 vis de plus au journal."""
        self._charger(site, NOMENCLATURE_MANQUANTE_CSV)
        site.service.consolidate_and_save(site.campagne)

        # 10 en bord de ligne + 3 stators × 4 vis + 6 sous-ensembles × 3 vis.
        assert site.journal() == {"P-1": Decimal("40")}

    def test_la_decomposition_le_montre(self, site):
        self._charger(site, NOMENCLATURE_MANQUANTE_CSV)
        result = site.service.consolidate(site.campagne, preview=True)
        eclates = {
            (b.parent_item, b.child_item): b.child_qty for b in result.breakdown
        }
        assert eclates[("SF-NU", "P-1")] == Decimal("18")

    def test_les_autres_assemblages_restent_signales(self, site):
        """Charger une nomenclature n'efface pas l'avertissement des autres."""
        self._charger(site, NOMENCLATURE_MANQUANTE_CSV)
        restants = {l["itemNumber"] for l in site.service.wip_without_bom(site.campagne)}
        assert restants == {"SF-EXC"}

    def test_une_nomenclature_chargee_desactivee_ne_change_rien(self, site):
        """Le cas qui déroute : le fichier est passé, l'avertissement reste.

        La raison, elle, a changé — et c'est elle qui dit quoi faire.
        """
        self._charger(site, NOMENCLATURE_DESACTIVEE_CSV)
        raisons = {
            l["itemNumber"]: l["reason"]
            for l in site.service.wip_without_bom(site.campagne)
        }
        assert raisons["SF-NU"] == "ALL_RETIRED"
