"""Une zone « saisie libre » qui porte une liste s'imprime avec sa liste.

Le drapeau « saisie libre » dit comment la zone a été créée ; il ne dit pas si
quelqu'un lui a, depuis, posé des articles. L'éditeur de mise en page, la saisie
ligne à ligne et la copie d'une campagne en posent sans y toucher. La zone
RECYCLAGE ATP (GENERIQUE) en était l'exemple : quinze lignes pré-imprimées à
l'écran, et « Imprimer la sélection » répondait qu'elle « n'a aucune liste
d'articles à imprimer ».

Ces contrôles portent sur trois choses :

* la règle d'impression juge la liste sur les lignes de la feuille ;
* la grille des zones, l'impression d'une feuille et l'impression groupée lisent
  toutes la même règle — c'est l'oubli d'un des trois qui avait laissé passer le
  défaut ;
* l'impression « tout » (``mode=counter``) sort chaque zone dans sa feuille à
  compter, liste ou vierge, en une seule pile.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from inventory.domain.enums import CampaignStatus, CountLineKind
from inventory.domain.printing import (
    PrintMode,
    available_print_modes,
    counter_mode,
    has_article_lines,
    print_refusal,
)


def _ligne(item_number: str = "", kind: CountLineKind = CountLineKind.ARTICLE):
    return SimpleNamespace(item_number=item_number, line_kind=kind)


class TestLaRegleJugeLaFeuilleEtNonLeDrapeau:
    @pytest.mark.parametrize("status", list(CampaignStatus))
    def test_une_zone_en_saisie_libre_qui_porte_une_liste_l_imprime(self, status):
        """Le cas RECYCLAGE ATP : la liste existe, elle s'imprime."""
        modes = available_print_modes(free_entry=True, has_list=True, status=status)
        assert PrintMode.LIST in modes
        # La liste vient en tête : c'est le document proposé par défaut.
        assert modes[0] is PrintMode.LIST
        assert print_refusal(
            PrintMode.LIST, free_entry=True, has_list=True, status=status
        ) is None

    def test_elle_garde_sa_grille_vierge(self):
        """Elle reste une zone en saisie libre : la grille vierge reste proposée."""
        assert PrintMode.BLANK in available_print_modes(
            free_entry=True, has_list=True, status=CampaignStatus.PREPARATION
        )

    def test_sans_ligne_le_refus_reste_juste(self):
        refusal = print_refusal(
            PrintMode.LIST, free_entry=True, has_list=False,
            status=CampaignStatus.PREPARATION,
        )
        assert refusal and "saisie libre" in refusal

    def test_une_zone_a_liste_sans_ligne_garde_le_mode_liste(self):
        """Elle attend sa liste : la grille vierge lui serait toujours refusée."""
        assert available_print_modes(
            free_entry=False, has_list=False, status=CampaignStatus.PREPARATION
        ) == (PrintMode.LIST,)

    def test_counter_n_est_jamais_un_mode_de_zone(self):
        """C'est un choix d'impression groupée, pas un document de la zone."""
        for free_entry in (True, False):
            for has_list in (True, False):
                for status in CampaignStatus:
                    assert PrintMode.COUNTER not in available_print_modes(
                        free_entry=free_entry, has_list=has_list, status=status
                    )


class TestCeQuiCompteCommeUneListe:
    def test_un_article(self):
        assert has_article_lines([_ligne("P-1")])

    def test_ni_un_intertitre_ni_une_ligne_vide(self):
        assert not has_article_lines([
            _ligne(kind=CountLineKind.SUBSECTION),
            _ligne(kind=CountLineKind.SPACER),
        ])

    def test_ni_une_ligne_d_article_sans_reference(self):
        assert not has_article_lines([_ligne("")])

    def test_rien(self):
        assert not has_article_lines([])


class TestLaFeuilleACompterDeChaqueZone:
    def test_la_liste_des_qu_il_y_en_a_une(self):
        assert counter_mode(free_entry=True, has_list=True) is PrintMode.LIST
        assert counter_mode(free_entry=False, has_list=True) is PrintMode.LIST

    def test_la_grille_vierge_pour_une_saisie_libre_sans_liste(self):
        assert counter_mode(free_entry=True, has_list=False) is PrintMode.BLANK

    def test_rien_pour_une_zone_a_liste_qui_n_en_a_pas_encore(self):
        """La sortir vierge ferait réécrire à la main une liste à charger."""
        assert counter_mode(free_entry=False, has_list=False) is None
        assert print_refusal(
            PrintMode.COUNTER, free_entry=False, has_list=False,
            status=CampaignStatus.PREPARATION,
        )


# --------------------------------------------------------------------------- #
# De bout en bout : la base, le service, le PDF
# --------------------------------------------------------------------------- #


def _texte(payload: bytes) -> str:
    import pypdfium2

    assert payload[:4] == b"%PDF"
    document = pypdfium2.PdfDocument(payload)
    try:
        return "\n".join(page.get_textpage().get_text_bounded() for page in document)
    finally:
        document.close()


@pytest.fixture(scope="module")
def db():
    from tests.early_count_db import disposable_database

    with disposable_database("inventaire_impression_libre") as database:
        yield database


@pytest.fixture
def site(db):
    """Trois zones : une à liste, une RECYCLAGE en saisie libre qui porte une
    liste, une en saisie libre restée vierge."""
    from tests.early_count_db import make_campaign

    from inventory.config import get_settings
    from inventory.db import new_id
    from inventory.db.repositories import SheetRepository
    from inventory.domain.enums import SheetPass
    from inventory.domain.models import CountSheetLine, Zone
    from inventory.services.context import ServiceContext
    from inventory.services.generic_service import GenericService
    from inventory.services.report_service import ReportService

    sheets = SheetRepository(db)
    campaign_id = make_campaign(db, f"IMP-{uuid.uuid4().hex[:8]}")

    def zone(code: str, *, free_entry: bool, articles: list[str]):
        z = sheets.create_zone(
            Zone(id=new_id(), campaign_id=campaign_id, code=code,
                 free_entry=free_entry),
            actor="alice",
        )
        sheets.ensure_sheets(campaign_id, z.id, [SheetPass.PASS_1], actor="alice")
        sheet = next(s for s in sheets.list_sheets(campaign_id) if s.zone_id == z.id)
        if articles:
            sheets.upsert_sheet_lines([
                CountSheetLine(
                    id=new_id(), sheet_id=sheet.id, campaign_id=campaign_id,
                    item_number=number, display_order=i,
                )
                for i, number in enumerate(articles)
            ], actor="alice")
        return z, sheet

    listed = zone("ZONE-LISTE", free_entry=False, articles=["L-0001", "L-0002"])
    recyclage = zone(
        "RECYCLAGE-ATP", free_entry=True,
        articles=[f"R-{i:04d}" for i in range(15)],
    )
    vierge = zone("ZONE-VIERGE", free_entry=True, articles=[])

    ctx = ServiceContext(actor="test", db=db, settings=get_settings())
    campaign = ctx.campaigns.get(campaign_id)
    return SimpleNamespace(
        reports=ReportService(ctx), generic=GenericService(ctx), campaign=campaign,
        listed=listed, recyclage=recyclage, vierge=vierge,
    )


@pytest.mark.postgres
class TestLaZoneRecyclageSImprimeAvecSaListe:
    def test_la_grille_des_zones_propose_la_liste(self, site):
        zones = {z["code"]: z for z in site.generic.list_zones(site.campaign)}
        assert zones["RECYCLAGE-ATP"]["printModes"][0] == "list"
        assert zones["ZONE-VIERGE"]["printModes"] == ["blank"]
        assert zones["ZONE-LISTE"]["printModes"] == ["list"]

    def test_l_impression_de_la_selection(self, site):
        """Le geste exact de la capture : la zone cochée, « Imprimer la sélection »."""
        payload, _name = site.reports.all_counting_sheets_pdf(
            site.campaign, mode=PrintMode.LIST, zone_ids=[site.recyclage[0].id]
        )
        texte = _texte(payload)
        assert "R-0000" in texte and "R-0014" in texte

    def test_l_impression_de_la_feuille_seule(self, site):
        payload, _name = site.reports.counting_sheet_pdf(
            site.campaign, site.recyclage[1].id, mode=PrintMode.LIST
        )
        assert "R-0007" in _texte(payload)


@pytest.mark.postgres
class TestToutImprimerEnUnePile:
    def test_chaque_zone_dans_sa_forme(self, site):
        payload, name = site.reports.all_counting_sheets_pdf(
            site.campaign, mode=PrintMode.COUNTER, blank_lines=20
        )
        texte = _texte(payload)
        # Les deux listes sont imprimées…
        assert "L-0001" in texte and "R-0014" in texte
        # … et la zone sans liste sort en grille vierge, dans la même pile.
        assert "ZONE-VIERGE" in texte
        assert "toutes-a-compter" in name

    def test_la_zone_vierge_sort_exactement_comme_une_feuille_vierge(self, site):
        """Même papier, au caractère près, que l'impression « vierge » seule.

        Le mode doit être résolu **et transmis** au rendu : une pile qui
        passerait « counter » tel quel au générateur sortirait quatre cases de
        bord de ligne là où la zone en demande soixante.
        """
        vierge = [site.vierge[0].id]
        tout, _ = site.reports.all_counting_sheets_pdf(
            site.campaign, mode=PrintMode.COUNTER, blank_lines=60, zone_ids=vierge
        )
        seule, _ = site.reports.all_counting_sheets_pdf(
            site.campaign, mode=PrintMode.BLANK, blank_lines=60, zone_ids=vierge
        )
        assert _texte(tout) == _texte(seule)

    def test_les_zones_a_liste_sortent_exactement_comme_sans_quantites(self, site):
        listes = [site.listed[0].id, site.recyclage[0].id]
        tout, _ = site.reports.all_counting_sheets_pdf(
            site.campaign, mode=PrintMode.COUNTER, blank_lines=60, zone_ids=listes
        )
        seule, _ = site.reports.all_counting_sheets_pdf(
            site.campaign, mode=PrintMode.LIST, zone_ids=listes
        )
        assert _texte(tout) == _texte(seule)

    def test_la_zone_vierge_ne_recoit_pas_la_liste_d_une_autre(self, site):
        payload, _name = site.reports.all_counting_sheets_pdf(
            site.campaign, mode=PrintMode.COUNTER, blank_lines=20,
            zone_ids=[site.vierge[0].id],
        )
        texte = _texte(payload)
        assert "ZONE-VIERGE" in texte
        assert "L-0001" not in texte and "R-0000" not in texte

    def test_une_pile_sans_zone_vierge_n_exige_pas_de_nombre_de_lignes(self, site):
        payload, _name = site.reports.all_counting_sheets_pdf(
            site.campaign, mode=PrintMode.COUNTER, blank_lines=0,
            zone_ids=[site.listed[0].id, site.recyclage[0].id],
        )
        assert "R-0000" in _texte(payload)

    def test_une_zone_vierge_sans_reglage_exige_son_nombre_de_lignes(self, site):
        from inventory.errors import ValidationError

        with pytest.raises(ValidationError):
            site.reports.all_counting_sheets_pdf(
                site.campaign, mode=PrintMode.COUNTER, blank_lines=0,
                zone_ids=[site.vierge[0].id],
            )
