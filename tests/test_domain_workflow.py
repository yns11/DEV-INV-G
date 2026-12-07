"""Campaign and zone state machines, and the freeze matrix."""

from __future__ import annotations

import datetime as dt

import pytest

from inventory.domain.enums import (
    CampaignStatus,
    JournalStatus,
    ZoneStatus,
)
from inventory.domain.models import ArbitrationLine
from inventory.domain.workflow import (
    arbitration_required,
    assert_campaign_transition,
    campaign_transition_blockers,
    derive_zone_status,
    mutability_of,
    zone_closure_blockers,
)
from inventory.errors import WorkflowError


class TestCampaignTransitions:
    def test_forward_path_is_allowed(self):
        assert_campaign_transition(CampaignStatus.PREPARATION, CampaignStatus.COUNTING)
        assert_campaign_transition(CampaignStatus.COUNTING, CampaignStatus.ANALYSIS)
        assert_campaign_transition(CampaignStatus.ANALYSIS, CampaignStatus.CLOSED)

    def test_skipping_a_phase_is_refused(self):
        with pytest.raises(WorkflowError):
            assert_campaign_transition(
                CampaignStatus.PREPARATION, CampaignStatus.ANALYSIS
            )

    def test_going_backwards_is_refused(self):
        with pytest.raises(WorkflowError):
            assert_campaign_transition(
                CampaignStatus.ANALYSIS, CampaignStatus.COUNTING
            )

    def test_a_closed_campaign_cannot_be_reopened(self):
        with pytest.raises(WorkflowError):
            assert_campaign_transition(CampaignStatus.CLOSED, CampaignStatus.ANALYSIS)


class TestFreezeMatrix:
    def test_preparation_allows_referentials_but_not_counting(self):
        editable = mutability_of(CampaignStatus.PREPARATION)
        assert editable.items and editable.boms and editable.thresholds
        assert not editable.count_journals and not editable.adjustments

    def test_counting_freezes_thresholds_but_keeps_zones_open(self):
        """The spec explicitly keeps GENERIQUE sheets creatable during counting."""
        editable = mutability_of(CampaignStatus.COUNTING)
        assert not editable.thresholds
        assert editable.zones and editable.count_sheets and editable.count_journals
        assert editable.book_stock
        assert editable.early_counts

    def test_articles_and_boms_stay_correctable_during_counting(self):
        """C'est en comptant qu'on découvre ce qui manque au référentiel.

        Un assemblage sans nomenclature se voyait écarté du journal consolidé
        faute de pouvoir charger la structure qui lui manquait : les
        nomenclatures gelaient à l'entrée en comptage, avec les seuils.
        """
        editable = mutability_of(CampaignStatus.COUNTING)
        assert editable.items and editable.boms

    def test_they_freeze_when_the_analysis_starts(self):
        """À partir de là, les écarts sont ce qu'on explique : ils ne bougent plus."""
        for status in (CampaignStatus.ANALYSIS, CampaignStatus.CLOSED):
            editable = mutability_of(status)
            assert not editable.items and not editable.boms

    def test_the_early_count_opens_in_preparation(self):
        """Un précomptage se fait **avant** le jour J, donc avant le comptage.

        La fenêtre s'ouvrait avec la phase de comptage. Compter deux
        emplacements obligeait alors à y passer la campagne, c'est-à-dire à
        geler le référentiel des semaines avant qu'il ne soit prêt : le
        dispositif exigeait, pour être utilisé, exactement ce qu'il permet
        d'éviter.

        Elle reste ouverte en comptage — un précomptage se charge encore au
        petit matin du jour J, et se descelle tant que le stock n'est pas gelé —
        et se ferme avec lui.
        """
        assert mutability_of(CampaignStatus.PREPARATION).early_counts
        assert mutability_of(CampaignStatus.COUNTING).early_counts
        assert not mutability_of(CampaignStatus.ANALYSIS).early_counts
        assert not mutability_of(CampaignStatus.CLOSED).early_counts

    def test_but_it_does_not_open_the_reference_with_it(self):
        """Ce que la préparation n'ouvre pas, et c'est le cœur de la décision.

        Un précomptage ne pose plus aucune référence : la référence de la
        campagne est unique — le stock ERP du jour J — et elle arrive au jour J.
        Ouvrir `book_stock` en préparation laisserait poser une seconde
        référence, antérieure, par la porte d'à côté.
        """
        editable = mutability_of(CampaignStatus.PREPARATION)
        assert not editable.book_stock
        assert not editable.count_journals

    def test_analysis_freezes_counting_and_opens_adjustments(self):
        editable = mutability_of(CampaignStatus.ANALYSIS)
        assert not editable.count_journals and not editable.count_sheets
        assert not editable.book_stock and not editable.locations
        assert editable.adjustments and editable.analysis

    def test_the_cause_opens_with_the_count_not_with_the_analysis(self):
        """Un écart se commente quand on l'a sous les yeux, et c'est le jour J.

        Celui qui parcourt une allée sait, ce jour-là, que la palette était en
        zone B ; trois semaines plus tard il le saura moins bien. Attendre le
        changement de phase pour noter ce qu'on vient de constater revient à ne
        pas le noter.

        Les deux bornes tiennent toujours : rien avant le comptage — il n'y a
        pas encore d'écart à commenter — et rien après la clôture.
        """
        assert mutability_of(CampaignStatus.COUNTING).analysis
        assert mutability_of(CampaignStatus.ANALYSIS).analysis
        assert not mutability_of(CampaignStatus.PREPARATION).analysis
        assert not mutability_of(CampaignStatus.CLOSED).analysis

    def test_but_the_count_does_not_open_the_adjustments_with_it(self):
        """Ce que l'ouverture de la cause au comptage n'emporte pas.

        Un ajustement déplace des quantités ; il attend que le comptage soit
        clos. C'est précisément ce que la cause n'est pas.
        """
        assert not mutability_of(CampaignStatus.COUNTING).adjustments
        assert mutability_of(CampaignStatus.COUNTING).count_entries

    def test_closed_freezes_everything_that_feeds_the_campaign_s_figures(self):
        """Une seule exception, et elle est nommée ici pour ne pas s'étendre.

        La réconciliation entre deux campagnes n'écrit que dans ses propres
        tables : elle ne change ni un écart, ni un IRA, ni un total que
        quelqu'un a validé. Et c'est une fois les deux inventaires terminés
        qu'on la fait — la figer à la clôture interdisait l'usage principal de
        la fonction. Tout le reste, y compris l'écart backflush qui entre dans
        l'écart d'inventaire, est bel et bien gelé.
        """
        editable = mutability_of(CampaignStatus.CLOSED)
        open_aspects = {
            name for name, value in editable.as_dict().items() if value
        }
        assert open_aspects == {"stockFlow"}

    def test_les_parametres_restent_ouverts_pendant_le_comptage(self):
        """Et c'est toute la raison de ne pas les avoir groupés aux seuils.

        Les seuils gèlent à l'entrée en comptage parce qu'ils décident ce qui
        sera signalé comme exception : les changer en cours de route changerait
        la liste sous les yeux de qui la traite.

        « Accepter des formules dans les comptages » décide seulement de ce
        qu'un champ de saisie accepte, et le besoin apparaît **le jour de
        l'inventaire**, devant la première feuille qui porte « 3*48+7 ». Gelé
        avec les seuils, ce réglage serait inatteignable au seul moment où il
        sert — c'est-à-dire inutile.
        """
        counting = mutability_of(CampaignStatus.COUNTING)

        assert counting.settings is True
        assert counting.thresholds is False, (
            "les deux ne gèlent pas au même moment ; s'ils convergent, ce "
            "contrôle n'a plus rien à dire"
        )

    def test_les_parametres_gelent_quand_la_saisie_s_arrete(self):
        """Plus rien n'est saisi en analyse : le réglage ne change plus rien à
        ce que la campagne contient, et le laisser ouvert promettrait un effet
        qu'il n'a pas."""
        assert mutability_of(CampaignStatus.PREPARATION).settings is True
        assert mutability_of(CampaignStatus.ANALYSIS).settings is False
        assert mutability_of(CampaignStatus.CLOSED).settings is False


class TestLesGestionnairesRestentModifiablesJusquALaCloture:
    """Ils ont longtemps partagé la garde des seuils. La règle n'était pas la leur.

    Un seuil décide de ce qui sera signalé comme exception, et le changer en
    cours de route changerait la liste sous les yeux de qui la traite : il gèle
    à l'entrée en comptage, et c'est juste.

    Un gestionnaire ne décide de rien. Ce n'est pas une habilitation mais un
    filtre — « mon périmètre » — et chacun garde le droit d'agir partout. Le
    figer ne protégeait aucun chiffre, et coûtait le seul moment où le personnel
    bouge vraiment : quelqu'un tombe malade le matin du jour J, un renfort
    arrive à midi, un entrepôt apparaît dans un import de l'après-midi. Le cycle
    de vie étant strictement en avant, corriger une adresse e-mail demandait de
    recréer la campagne.
    """

    def test_ils_sont_ouverts_pendant_le_comptage(self):
        assert mutability_of(CampaignStatus.COUNTING).managers is True

    def test_et_pendant_l_analyse_qui_dure_des_semaines(self):
        assert mutability_of(CampaignStatus.ANALYSIS).managers is True

    def test_des_la_preparation_evidemment(self):
        assert mutability_of(CampaignStatus.PREPARATION).managers is True

    def test_mais_plus_une_fois_la_campagne_close(self):
        """Le dossier est immuable, et qui a compté quoi en fait partie."""
        assert mutability_of(CampaignStatus.CLOSED).managers is False

    def test_ils_ne_gelent_plus_avec_les_seuils(self):
        """Le fond du changement. S'ils reconvergent, ce contrôle le dit."""
        for status in (CampaignStatus.COUNTING, CampaignStatus.ANALYSIS):
            editable = mutability_of(status)
            assert editable.managers is True
            assert editable.thresholds is False, (
                f"au statut {status}, les deux aspects ont de nouveau la même "
                "valeur : la séparation n'a plus rien à garantir"
            )

    def test_ils_ne_gelent_pas_non_plus_avec_les_zones(self):
        """L'affectation d'une zone est portée par cet aspect, pas par `zones`.

        La zone se fige à l'analyse — elle porte des quantités relevées sur le
        terrain. Son gestionnaire n'est qu'un filtre, et le réaffecter est
        précisément ce qu'on fait quand l'analyse se répartit.
        """
        analysis = mutability_of(CampaignStatus.ANALYSIS)
        assert analysis.managers is True
        assert analysis.zones is False


class TestTransitionBlockers:
    def test_counting_has_no_structural_prerequisite(self):
        assert campaign_transition_blockers(
            CampaignStatus.PREPARATION, CampaignStatus.COUNTING
        ) == []

    def test_analysis_requires_a_frozen_book_stock(self):
        blockers = campaign_transition_blockers(
            CampaignStatus.COUNTING, CampaignStatus.ANALYSIS, book_stock_frozen=False
        )
        assert any(b.code == "BOOK_STOCK_NOT_FROZEN" for b in blockers)

    def test_analysis_requires_every_journal_to_be_complete(self):
        blockers = campaign_transition_blockers(
            CampaignStatus.COUNTING,
            CampaignStatus.ANALYSIS,
            book_stock_frozen=True,
            journal_statuses=[JournalStatus.POSTED, JournalStatus.PENDING],
        )
        assert any(b.code == "JOURNALS_NOT_POSTED" for b in blockers)

    def test_book_enforced_counts_as_complete(self):
        blockers = campaign_transition_blockers(
            CampaignStatus.COUNTING,
            CampaignStatus.ANALYSIS,
            book_stock_frozen=True,
            journal_statuses=[JournalStatus.POSTED, JournalStatus.BOOK_ENFORCED],
        )
        assert blockers == []

    def test_analysis_requires_every_zone_to_be_done(self):
        blockers = campaign_transition_blockers(
            CampaignStatus.COUNTING,
            CampaignStatus.ANALYSIS,
            book_stock_frozen=True,
            zone_statuses=[ZoneStatus.DONE, ZoneStatus.IN_PROGRESS],
        )
        assert any(b.code == "ZONES_NOT_DONE" for b in blockers)


class TestZoneStatus:
    """Trois états, dont deux se lisent dans les quantités.

    Une feuille n'a plus d'état propre. Elle en a eu quatre, qu'il fallait faire
    avancer à la main deux fois par zone alors qu'aucune écriture n'en dépendait :
    le papier partait au comptage que le bouton ait été cliqué ou non, et les
    quantités s'enregistraient dans tous les cas.
    """

    def test_pending_when_nothing_has_been_counted(self):
        assert derive_zone_status(counted_lines=0, closed=False) is ZoneStatus.PENDING

    def test_in_progress_as_soon_as_one_quantity_exists(self):
        """Rien à cliquer : saisir la première quantité *est* le démarrage."""
        assert (
            derive_zone_status(counted_lines=1, closed=False)
            is ZoneStatus.IN_PROGRESS
        )

    def test_done_is_the_human_decision(self):
        assert derive_zone_status(counted_lines=42, closed=True) is ZoneStatus.DONE

    def test_a_zone_closed_without_a_single_count_is_still_done(self):
        """Une zone vide déclarée finie l'est : c'est le cas de la salle où il
        n'y avait rien à compter, et la déduire du contraire bloquerait la
        campagne sur une zone qui n'a rien à dire."""
        assert derive_zone_status(counted_lines=0, closed=True) is ZoneStatus.DONE


class TestClosingAZone:
    def test_an_open_discrepancy_refuses_the_closure(self):
        """Fermer sur un écart non tranché promettrait à la consolidation une
        quantité qui n'existe pas encore."""
        message = zone_closure_blockers(pending_arbitrations=3)
        assert "3 écart" in message
        assert "Arbitrez" in message

    def test_nothing_pending_lets_it_close(self):
        assert zone_closure_blockers(pending_arbitrations=0) == ""


class TestArbitrationRequired:
    def _line(self, q1, q2, arbitrated=None, decided=False) -> ArbitrationLine:
        return ArbitrationLine(
            id="a", campaign_id="c", zone_id="z", item_number="P-1",
            section="LINE_SIDE", qty_pass_1=q1, qty_pass_2=q2,
            qty_arbitrated=arbitrated,
            decided_at=dt.datetime(2026, 6, 30, tzinfo=dt.UTC) if decided else None,
        )

    def test_agreement_needs_nothing(self):
        assert arbitration_required([self._line(10, 10)]) == []

    def test_any_difference_requires_a_decision_by_default(self):
        assert len(arbitration_required([self._line(10, 11)])) == 1

    def test_a_decided_line_is_not_pending(self):
        assert arbitration_required(
            [self._line(10, 11, arbitrated=11, decided=True)]
        ) == []

    def test_a_pre_filled_line_is_still_pending(self):
        """A quantity sitting in a field is not a decision somebody made."""
        assert len(arbitration_required([self._line(10, 11, arbitrated=11)])) == 1

    def test_tolerance_absorbs_a_small_relative_gap(self):
        from decimal import Decimal

        assert arbitration_required(
            [self._line(100, 99)], tolerance=Decimal("0.02")
        ) == []
        assert len(
            arbitration_required([self._line(100, 90)], tolerance=Decimal("0.02"))
        ) == 1
