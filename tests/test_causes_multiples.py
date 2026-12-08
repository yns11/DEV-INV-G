"""Plusieurs causes par écart, et un référentiel qui s'allonge depuis l'écran.

Ce qui manquait
---------------
Un écart portait **une** cause. −412 pièces, c'est souvent un transfert non
saisi *et* un rebut non déclaré : en choisir une pour le rapport revient à taire
l'autre, et celle qu'on tait est celle que le plan d'action de la campagne
suivante n'adressera pas.

Et le référentiel était figé à ses quatorze lignes d'origine. On s'aperçoit
qu'il en manque une en analysant — pas en préparant.

Ce que ces contrôles fixent
---------------------------
* jusqu'à **trois** causes par écart, chacune avec son commentaire et, si on
  sait la chiffrer, sa part ; jamais quatre, jamais deux fois la même, jamais
  plus de cent pour cent — et la somme n'a pas à faire cent ;
* ce que chaque cause pèse dans la répartition, y compris la part que personne
  n'explique encore ;
* la cause et le commentaire de toujours restent le reflet de la première ;
* le référentiel se complète **à toute phase**, clôture comprise, par qui peut
  écrire sur la campagne — et par lui seul ;
* une cause désactivée ne se propose plus mais ne quitte aucun écart ;
* la reprise recopie les causes déjà posées, et un point de restauration les
  ramène ;
* l'export et la publication portent la répartition.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

import pytest
from pydantic import ValidationError as PydanticValidationError

from inventory.domain.causes import (
    MAX_CAUSES,
    split,
    split_by_cause,
    summarise,
    validate_causes,
)
from inventory.domain.enums import CampaignStatus
from inventory.domain.models import (
    AssignableCause,
    Campaign,
    CauseShare,
    Item,
    VarianceAnalysis,
)
from inventory.errors import (
    ConflictError,
    FrozenError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

RACINE = Path(__file__).resolve().parent.parent
MIGRATION = RACINE / "app" / "inventory" / "db" / "migrations" / "037_causes_multiples.sql"

A, B, C = "P-A", "P-B", "P-C"
TOUTES = (A, B, C)

#: Des codes du référentiel réel : les causes sont une clé étrangère.
RECEPTION, TRANSFERT, REBUT, BACKFLUSH, AUTRE = "1", "3", "7", "11", "99"
CONNUES = {RECEPTION, TRANSFERT, REBUT, BACKFLUSH, AUTRE}


def cause(code: str, part: str | None = None, commentaire: str = "") -> CauseShare:
    return CauseShare(
        cause_code=code,
        comment=commentaire,
        share_pct=None if part is None else Decimal(part),
    )


# =============================================================================
# Ce qu'on accepte
# =============================================================================
class TestCeQuOnAccepte:
    def test_trois_causes_passent(self):
        causes = [cause(RECEPTION), cause(TRANSFERT), cause(REBUT)]
        assert validate_causes(causes, known=CONNUES) == []

    def test_la_limite_est_bien_trois(self):
        assert MAX_CAUSES == 3

    def test_une_quatrieme_est_refusee(self):
        causes = [cause(c) for c in (RECEPTION, TRANSFERT, REBUT, AUTRE)]
        problemes = validate_causes(causes, known=CONNUES)
        assert len(problemes) == 1
        assert "au plus 3 causes" in problemes[0]
        assert "4" in problemes[0]

    def test_aucune_cause_est_un_etat_valide(self):
        """Retirer toutes les causes d'un écart doit rester possible."""
        assert validate_causes([], known=CONNUES) == []

    def test_une_cause_inconnue_est_nommee_avec_son_rang(self):
        problemes = validate_causes(
            [cause(RECEPTION), cause("VOL")], known=CONNUES
        )
        assert problemes == [
            "Cause n°2 : « VOL » n'existe pas dans le référentiel des causes."
        ]

    def test_la_meme_cause_deux_fois_est_refusee(self):
        problemes = validate_causes(
            [cause(TRANSFERT, "60"), cause(TRANSFERT, "40")], known=CONNUES
        )
        assert len(problemes) == 1
        assert problemes[0].startswith("Cause n°2")
        assert "déjà retenue" in problemes[0]

    def test_une_ligne_sans_cause_est_signalee(self):
        problemes = validate_causes([cause(RECEPTION), cause("")], known=CONNUES)
        assert problemes == ["Cause n°2 : aucune cause n'est choisie."]

    @pytest.mark.parametrize("part", ["0", "-5", "100.01", "250"])
    def test_une_part_hors_bornes_est_refusee(self, part):
        problemes = validate_causes([cause(RECEPTION, part)], known=CONNUES)
        assert any("entre 0 et 100" in p for p in problemes)

    @pytest.mark.parametrize("part", ["0.01", "50", "100"])
    def test_les_bornes_elles_memes(self, part):
        """Cent pour cent sur une seule cause est le cas le plus ordinaire."""
        assert validate_causes([cause(RECEPTION, part)], known=CONNUES) == []

    def test_les_parts_ne_depassent_pas_cent(self):
        problemes = validate_causes(
            [cause(RECEPTION, "60"), cause(TRANSFERT, "50")], known=CONNUES
        )
        assert problemes == [
            "Les parts totalisent 110 % : elles ne peuvent pas dépasser 100 %."
        ]

    def test_cent_tout_juste_passe(self):
        causes = [cause(RECEPTION, "60"), cause(TRANSFERT, "40")]
        assert validate_causes(causes, known=CONNUES) == []

    def test_la_somme_n_a_pas_a_faire_cent(self):
        """Exiger le total obligerait à inventer la part qu'on n'a pas comprise."""
        causes = [cause(RECEPTION, "30"), cause(TRANSFERT, "20")]
        assert validate_causes(causes, known=CONNUES) == []

    def test_le_pourcentage_est_facultatif(self):
        causes = [cause(RECEPTION, "30"), cause(TRANSFERT)]
        assert validate_causes(causes, known=CONNUES) == []

    def test_tous_les_problemes_sont_rendus_d_un_coup(self):
        """L'écran les affiche ensemble plutôt que de les faire découvrir un à un."""
        problemes = validate_causes(
            [cause("VOL", "80"), cause(RECEPTION, "80")], known=CONNUES
        )
        assert len(problemes) == 2


# =============================================================================
# Ce que chaque cause pèse
# =============================================================================
class TestCeQueChaqueCausePese:
    def test_sans_cause_tout_reste_a_expliquer(self):
        assert split([]) == ([], Decimal(1))

    def test_une_cause_seule_pese_tout(self):
        """Exactement ce qu'elle pesait quand il n'y en avait qu'une."""
        assert split([cause(RECEPTION)]) == ([(RECEPTION, Decimal(1))], Decimal(0))

    def test_une_part_chiffree_pese_ce_qu_elle_annonce(self):
        parts, reste = split([cause(RECEPTION, "60"), cause(TRANSFERT, "40")])
        assert parts == [(RECEPTION, Decimal("0.6")), (TRANSFERT, Decimal("0.4"))]
        assert reste == 0

    def test_les_non_chiffrees_se_partagent_a_egalite(self):
        parts, reste = split([cause(RECEPTION), cause(TRANSFERT)])
        assert parts == [(RECEPTION, Decimal("0.5")), (TRANSFERT, Decimal("0.5"))]
        assert reste == 0

    def test_elles_se_partagent_ce_que_les_autres_laissent(self):
        parts, reste = split(
            [cause(RECEPTION, "50"), cause(TRANSFERT), cause(REBUT)]
        )
        assert parts == [
            (RECEPTION, Decimal("0.5")),
            (TRANSFERT, Decimal("0.25")),
            (REBUT, Decimal("0.25")),
        ]
        assert reste == 0

    def test_le_reste_non_attribue_se_voit(self):
        """Toutes chiffrées, total sous cent : la différence n'est à personne."""
        parts, reste = split([cause(RECEPTION, "60"), cause(TRANSFERT, "30")])
        assert parts == [(RECEPTION, Decimal("0.6")), (TRANSFERT, Decimal("0.3"))]
        assert reste == Decimal("0.1")

    def test_une_cause_non_chiffree_absorbe_le_reste(self):
        _, reste = split([cause(RECEPTION, "60"), cause(TRANSFERT)])
        assert reste == 0

    @pytest.mark.parametrize(
        "causes",
        [
            [],
            [cause(RECEPTION)],
            [cause(RECEPTION, "33.33"), cause(TRANSFERT, "33.33"), cause(REBUT)],
            [cause(RECEPTION, "12.5"), cause(TRANSFERT, "40")],
            [cause(RECEPTION), cause(TRANSFERT), cause(REBUT)],
        ],
    )
    def test_rien_ne_se_perd_ni_ne_se_cree(self, causes):
        parts, reste = split(causes)
        total = sum((f for _, f in parts), Decimal(0)) + reste
        assert abs(total - 1) < Decimal("1e-20")

    def test_l_ordre_des_causes_est_garde(self):
        parts, _ = split([cause(REBUT), cause(RECEPTION), cause(TRANSFERT)])
        assert [code for code, _ in parts] == [REBUT, RECEPTION, TRANSFERT]


class _Ligne:
    def __init__(self, article: str, valeur: str) -> None:
        self.item_number = article
        self.variance_value = Decimal(valeur)


def _analyse(article: str, *causes: CauseShare) -> VarianceAnalysis:
    return VarianceAnalysis(
        id=str(uuid.uuid4()), campaign_id="c", item_number=article,
        causes=list(causes),
    )


REFERENTIEL = {
    code: AssignableCause(code=code, label=f"cause {code}", family="F")
    for code in CONNUES
}


class TestLaRepartitionParCause:
    def _repartition(self, lignes, analyses):
        return split_by_cause(
            lignes,
            analyses={a.item_number: a for a in analyses},
            causes=REFERENTIEL,
        )

    def _par_code(self, resultat):
        return {r["code"]: r for r in resultat["rows"]}

    def test_un_ecart_se_partage_entre_ses_causes(self):
        resultat = self._repartition(
            [_Ligne(A, "-1000")],
            [_analyse(A, cause(TRANSFERT, "60"), cause(REBUT, "40"))],
        )
        par_code = self._par_code(resultat)
        assert par_code[TRANSFERT]["value"] == pytest.approx(-600)
        assert par_code[REBUT]["value"] == pytest.approx(-400)
        assert par_code[TRANSFERT]["absValue"] == pytest.approx(600)
        assert resultat["unassignedShare"] == 0

    def test_il_n_est_pas_attribue_en_entier_a_la_premiere(self):
        """Le défaut que le partage corrige : la seconde cause disparaissait."""
        resultat = self._repartition(
            [_Ligne(A, "-1000")],
            [_analyse(A, cause(TRANSFERT), cause(REBUT))],
        )
        par_code = self._par_code(resultat)
        assert par_code[TRANSFERT]["value"] == pytest.approx(-500)
        assert par_code[REBUT]["value"] == pytest.approx(-500)

    def test_la_part_non_chiffree_va_au_non_affecte(self):
        resultat = self._repartition(
            [_Ligne(A, "-1000")],
            [_analyse(A, cause(TRANSFERT, "70"))],
        )
        par_code = self._par_code(resultat)
        assert par_code[TRANSFERT]["absValue"] == pytest.approx(700)
        assert par_code[None]["absValue"] == pytest.approx(300)
        assert par_code[None]["label"] == "Non affecté"
        assert resultat["unassignedShare"] == pytest.approx(0.3)

    def test_un_ecart_sans_analyse_est_non_affecte_en_entier(self):
        resultat = self._repartition([_Ligne(A, "250")], [])
        assert [r["code"] for r in resultat["rows"]] == [None]
        assert resultat["unassignedShare"] == 1

    def test_un_ecart_partage_compte_pour_chaque_cause(self):
        """`items` dit où la cause figure, pas des fractions d'écart."""
        resultat = self._repartition(
            [_Ligne(A, "-1000"), _Ligne(B, "-200")],
            [
                _analyse(A, cause(TRANSFERT, "60"), cause(REBUT, "40")),
                _analyse(B, cause(TRANSFERT)),
            ],
        )
        par_code = self._par_code(resultat)
        assert par_code[TRANSFERT]["items"] == 2
        assert par_code[REBUT]["items"] == 1
        assert par_code[TRANSFERT]["absValue"] == pytest.approx(800)

    def test_les_parts_de_la_carte_font_un(self):
        resultat = self._repartition(
            [_Ligne(A, "-1000"), _Ligne(B, "300")],
            [_analyse(A, cause(TRANSFERT, "60"), cause(REBUT, "30"))],
        )
        assert sum(r["share"] for r in resultat["rows"]) == pytest.approx(1)

    def test_un_ecart_nul_ne_pese_rien(self):
        resultat = self._repartition(
            [_Ligne(A, "0")], [_analyse(A, cause(TRANSFERT))]
        )
        assert resultat["rows"] == []

    def test_la_cause_porte_son_libelle_et_sa_famille(self):
        resultat = self._repartition(
            [_Ligne(A, "-10")], [_analyse(A, cause(TRANSFERT))]
        )
        ligne = resultat["rows"][0]
        assert (ligne["label"], ligne["family"]) == ("cause 3", "F")

    def test_la_plus_lourde_vient_en_tete_et_le_non_affecte_en_queue(self):
        resultat = self._repartition(
            [_Ligne(A, "-100"), _Ligne(B, "-900"), _Ligne(C, "5000")],
            [_analyse(A, cause(TRANSFERT)), _analyse(B, cause(REBUT))],
        )
        assert [r["code"] for r in resultat["rows"]] == [REBUT, TRANSFERT, None]


class TestSurUneLigneDExport:
    def test_code_part_et_commentaire(self):
        texte = summarise(
            [
                cause(TRANSFERT, "60", "transfert non saisi"),
                cause(REBUT, "40", "rebut du 12"),
            ]
        )
        assert texte == "3 (60 %) : transfert non saisi ; 7 (40 %) : rebut du 12"

    def test_sans_part_ni_commentaire_il_reste_le_code(self):
        assert summarise([cause(AUTRE)]) == "99"

    def test_une_part_decimale_ne_traine_pas_de_zeros(self):
        assert summarise([cause(RECEPTION, "33.50")]) == "1 (33.5 %)"

    def test_une_part_ronde_ne_passe_pas_en_notation_scientifique(self):
        """`Decimal('100').normalize()` vaut `1E+2` : illisible dans un tableur."""
        assert summarise([cause(RECEPTION, "100")]) == "1 (100 %)"

    def test_rien_ne_donne_rien(self):
        assert summarise([]) == ""


# =============================================================================
# La cause de toujours reste le reflet de la première
# =============================================================================
class TestLeRefletDeLaPremiere:
    def _analyse(self, **champs) -> VarianceAnalysis:
        return VarianceAnalysis(
            id="a", campaign_id="c", item_number=A, **champs
        )

    def test_la_premiere_cause_donne_le_code_et_le_commentaire(self):
        analyse = self._analyse(
            causes=[cause(TRANSFERT, "60", "bac B"), cause(REBUT, "40", "rebut")],
            comment="ancien commentaire",
        )
        assert (analyse.cause_code, analyse.comment) == (TRANSFERT, "bac B")

    def test_l_ancienne_forme_devient_une_liste_d_une_cause(self):
        """La vue Causes et l'acceptation d'une proposition l'emploient encore."""
        analyse = self._analyse(cause_code=AUTRE, comment="à qualifier")
        assert analyse.causes == [cause(AUTRE, None, "à qualifier")]

    def test_sans_cause_le_commentaire_reste_celui_de_l_ecart(self):
        analyse = self._analyse(comment="constat avant décision")
        assert analyse.causes == []
        assert analyse.cause_code is None
        assert analyse.comment == "constat avant décision"


# =============================================================================
# Le contrat de l'API
# =============================================================================
class TestLeContratDeLAPI:
    def test_la_demande_refuse_une_quatrieme_cause(self):
        from inventory.api.schemas import AnalysisRequest

        with pytest.raises(PydanticValidationError):
            AnalysisRequest.model_validate({
                "itemNumber": A,
                "causes": [{"causeCode": c} for c in ("1", "2", "3", "4")],
            })

    @pytest.mark.parametrize("part", [0, -1, 100.5])
    def test_une_part_hors_bornes_n_entre_pas(self, part):
        from inventory.api.schemas import CauseSharePayload

        with pytest.raises(PydanticValidationError):
            CauseSharePayload.model_validate({"causeCode": "1", "sharePct": part})

    def test_la_part_est_facultative(self):
        from inventory.api.schemas import CauseSharePayload

        assert CauseSharePayload.model_validate({"causeCode": "1"}).share_pct is None

    def test_sans_liste_l_ancienne_forme_reste_lisible(self):
        """`causes` absent ≠ `causes` vide : le second efface, le premier non."""
        from inventory.api.schemas import AnalysisRequest

        demande = AnalysisRequest.model_validate({"itemNumber": A, "causeCode": "1"})
        assert demande.causes is None

    @pytest.mark.parametrize(
        ("methode", "chemin"),
        [
            ("GET", "/api/campaigns/{campaign_id}/analysis/causes"),
            ("POST", "/api/campaigns/{campaign_id}/analysis/causes"),
            ("PUT", "/api/campaigns/{campaign_id}/analysis/causes/{code}"),
        ],
    )
    def test_les_routes_du_referentiel_existent(self, methode, chemin):
        """La classe de défaut de ce dépôt : un service écrit que rien n'atteint."""
        from inventory.api.app import create_app

        routes = {
            (m, r.path)
            for r in create_app().routes
            if getattr(r, "methods", None)
            for m in r.methods
        }
        assert (methode, chemin) in routes


# =============================================================================
# En base
# =============================================================================
@pytest.fixture(scope="module")
def db():
    from tests.early_count_db import disposable_database

    with disposable_database("inventaire_causes_multiples") as database:
        yield database


def _campagne(campaign_id: str, statut: CampaignStatus) -> Campaign:
    return Campaign(
        id=campaign_id,
        code=f"CM-{campaign_id[:8]}",
        label="",
        count_date=dt.date(2026, 12, 4),
        status=statut,
        created_by="test",
        created_at=dt.datetime(2026, 12, 1, tzinfo=dt.UTC),
    )


@pytest.fixture
def campaign(db):
    from tests.early_count_db import make_campaign

    campaign_id = make_campaign(db, f"CM-{uuid.uuid4().hex[:8]}")
    with db.transaction() as conn:
        conn.execute(
            "UPDATE campaign SET status='ANALYSIS' WHERE id=%s", (campaign_id,)
        )
    return _campagne(campaign_id, CampaignStatus.ANALYSIS)


def _contexte(db, acteur: str = "test"):
    from inventory.config import get_settings
    from inventory.services.context import ServiceContext

    return ServiceContext(actor=acteur, db=db, settings=get_settings())


@pytest.fixture
def ctx(db, campaign):
    contexte = _contexte(db)
    contexte.referentials.upsert_items(
        [
            Item(campaign_id=campaign.id, item_number=n, name=n, std_price=Decimal(1))
            for n in TOUTES
        ],
        actor="test",
    )
    return contexte


@pytest.fixture
def service(ctx):
    from inventory.services.cause_service import CauseService

    return CauseService(ctx)


def _causes(ctx, campaign: Campaign, article: str = A) -> list[CauseShare]:
    analyses = {a.item_number: a for a in ctx.analysis.list_analyses(campaign.id)}
    return analyses[article].causes if article in analyses else []


def _lignes(db, campaign: Campaign, article: str = A) -> list[tuple]:
    """Ce que la base porte vraiment, sans passer par le dépôt."""
    with db.transaction() as conn:
        rows = conn.execute(
            "SELECT position, cause_code, comment, share_pct FROM variance_cause "
            "WHERE campaign_id = %s AND item_number = %s ORDER BY position",
            (campaign.id, article),
        ).fetchall()
    return [
        (r["position"], r["cause_code"], r["comment"], r["share_pct"]) for r in rows
    ]


def _code_neuf() -> str:
    """Un code libre : le référentiel est de site, donc partagé par ces contrôles."""
    return f"N{uuid.uuid4().hex[:6]}"


TROIS = [
    cause(TRANSFERT, "50", "transfert non saisi"),
    cause(REBUT, "30", "rebut du 12"),
    cause(AUTRE, None, "à qualifier"),
]


@pytest.mark.postgres
class TestTroisCausesSurUnEcart:
    def test_elles_s_enregistrent_dans_l_ordre_avec_part_et_commentaire(
        self, service, ctx, campaign
    ):
        service.save(campaign, item_number=A, causes=TROIS)

        assert _causes(ctx, campaign) == TROIS

    def test_la_base_les_porte_une_par_ligne(self, service, db, campaign):
        service.save(campaign, item_number=A, causes=TROIS)

        assert _lignes(db, campaign) == [
            (1, TRANSFERT, "transfert non saisi", Decimal("50.00")),
            (2, REBUT, "rebut du 12", Decimal("30.00")),
            (3, AUTRE, "à qualifier", None),
        ]

    def test_la_cause_de_toujours_reflete_la_premiere(self, service, db, campaign):
        """Ce que lisent la clôture, les exports et la publication."""
        service.save(campaign, item_number=A, causes=TROIS)

        with db.transaction() as conn:
            ligne = conn.execute(
                "SELECT cause_code, comment FROM variance_analysis "
                "WHERE campaign_id = %s AND item_number = %s",
                (campaign.id, A),
            ).fetchone()
        assert (ligne["cause_code"], ligne["comment"]) == (
            TRANSFERT, "transfert non saisi",
        )

    def test_ce_qui_est_rendu_est_ce_qui_a_ete_ecrit(self, service, campaign):
        rendue = service.save(campaign, item_number=A, causes=TROIS)
        assert rendue.causes == TROIS
        assert rendue.cause_code == TRANSFERT

    def test_reenregistrer_remplace_et_ne_cumule_pas(self, service, ctx, db, campaign):
        service.save(campaign, item_number=A, causes=TROIS)
        service.save(campaign, item_number=A, causes=[cause(REBUT, "100", "tout")])

        assert _causes(ctx, campaign) == [cause(REBUT, "100", "tout")]
        assert len(_lignes(db, campaign)) == 1

    def test_changer_l_ordre_change_la_principale(self, service, ctx, campaign):
        service.save(campaign, item_number=A, causes=TROIS)
        service.save(campaign, item_number=A, causes=list(reversed(TROIS)))

        assert [c.cause_code for c in _causes(ctx, campaign)] == [
            AUTRE, REBUT, TRANSFERT,
        ]
        assert ctx.analysis.list_analyses(campaign.id)[0].cause_code == AUTRE

    def test_une_liste_vide_retire_toutes_les_causes(self, service, ctx, db, campaign):
        """La liste, quand elle est donnée, décide — même vide."""
        service.save(campaign, item_number=A, causes=TROIS)
        service.save(
            campaign, item_number=A, causes=[], cause_code=AUTRE,
            comment="constat gardé",
        )

        assert _lignes(db, campaign) == []
        analyse = ctx.analysis.list_analyses(campaign.id)[0]
        assert analyse.cause_code is None
        assert analyse.comment == "constat gardé"

    def test_l_ancienne_forme_ecrit_toujours_une_cause(self, service, db, campaign):
        service.save(campaign, item_number=A, cause_code=RECEPTION, comment="quai 2")

        assert _lignes(db, campaign) == [(1, RECEPTION, "quai 2", None)]

    def test_les_causes_d_un_article_ne_touchent_pas_celles_d_un_autre(
        self, service, ctx, campaign
    ):
        service.save(campaign, item_number=A, causes=TROIS)
        service.save(campaign, item_number=B, causes=[cause(RECEPTION)])
        service.save(campaign, item_number=A, causes=[cause(REBUT)])

        assert _causes(ctx, campaign, B) == [cause(RECEPTION)]

    def test_ni_celles_d_une_autre_campagne(self, service, ctx, db, campaign):
        from tests.early_count_db import make_campaign

        autre_id = make_campaign(db, f"CM-{uuid.uuid4().hex[:8]}")
        autre = _campagne(autre_id, CampaignStatus.ANALYSIS)
        service.save(autre, item_number=A, causes=TROIS)
        service.save(campaign, item_number=A, causes=[cause(RECEPTION)])
        service.save(campaign, item_number=A, causes=[])

        assert _causes(ctx, autre) == TROIS

    def test_la_proposition_du_modele_survit(self, service, ctx, db, campaign):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO variance_analysis (id, campaign_id, item_number, "
                "ai_suggested_cause, ai_confidence, ai_rationale) "
                "VALUES (%s, %s, %s, %s, 0.8, 'vu dans les mouvements')",
                (str(uuid.uuid4()), campaign.id, A, BACKFLUSH),
            )
        service.save(campaign, item_number=A, causes=TROIS)

        analyse = ctx.analysis.list_analyses(campaign.id)[0]
        assert analyse.ai_suggested_cause == BACKFLUSH
        assert analyse.ai_rationale == "vu dans les mouvements"

    def test_l_audit_nomme_toutes_les_causes(self, service, ctx, campaign):
        service.save(campaign, item_number=A, causes=TROIS)

        trace = ctx.audit.list(campaign.id, entity_type="variance_analysis")[0]
        assert trace.summary == f"{A} : cause 3 + 7 + 99"


@pytest.mark.postgres
class TestCeQuiEstRefuseNEcritRien:
    @pytest.mark.parametrize(
        ("causes", "attendu"),
        [
            ([cause(c) for c in ("1", "3", "7", "99")], "au plus 3 causes"),
            ([cause(RECEPTION), cause("VOL")], "n'existe pas"),
            ([cause(REBUT, "50"), cause(REBUT, "50")], "déjà retenue"),
            ([cause(RECEPTION, "70"), cause(REBUT, "40")], "dépasser 100"),
        ],
    )
    def test_le_refus_dit_pourquoi(self, service, db, campaign, causes, attendu):
        service.save(campaign, item_number=A, causes=[cause(TRANSFERT, None, "avant")])

        with pytest.raises(ValidationError, match=attendu):
            service.save(campaign, item_number=A, causes=causes)

        assert _lignes(db, campaign) == [(1, TRANSFERT, "avant", None)]

    def test_le_lot_refuse_de_la_meme_facon(self, service, db, campaign):
        with pytest.raises(ValidationError, match="dépasser 100"):
            service.save_many(
                campaign, item_numbers=[A, B],
                causes=[cause(RECEPTION, "70"), cause(REBUT, "40")],
            )
        assert _lignes(db, campaign, A) == [] and _lignes(db, campaign, B) == []

    def test_les_problemes_sont_joints_au_refus(self, service, campaign):
        with pytest.raises(ValidationError) as refus:
            service.save(
                campaign, item_number=A,
                causes=[cause("VOL", "80"), cause(RECEPTION, "80")],
            )
        assert len(refus.value.details["problems"]) == 2

    def test_la_base_refuse_seule_une_quatrieme_position(self, service, db, campaign):
        """La dernière barrière : une écriture qui contournerait le service."""
        import psycopg

        service.save(campaign, item_number=A, causes=TROIS)
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction() as conn:
            conn.execute(
                "INSERT INTO variance_cause (campaign_id, item_number, position, "
                "cause_code) VALUES (%s, %s, 4, %s)",
                (campaign.id, A, RECEPTION),
            )

    def test_et_la_meme_cause_deux_fois(self, service, db, campaign):
        import psycopg

        service.save(campaign, item_number=A, causes=[cause(RECEPTION)])
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction() as conn:
            conn.execute(
                "INSERT INTO variance_cause (campaign_id, item_number, position, "
                "cause_code) VALUES (%s, %s, 2, %s)",
                (campaign.id, A, RECEPTION),
            )

    def test_la_phase_garde_toujours_l_affectation(self, service, campaign):
        """Le référentiel s'ouvre à toute phase ; l'affectation, non."""
        with pytest.raises(FrozenError):
            service.save(
                _campagne(campaign.id, CampaignStatus.CLOSED),
                item_number=A, causes=TROIS,
            )


@pytest.mark.postgres
class TestPlusieursCausesSurUnLot:
    def test_le_lot_pose_les_memes_causes_partout(self, service, ctx, campaign):
        posees = service.save_many(
            campaign, item_numbers=[A, B],
            causes=[cause(TRANSFERT, "60", "inventaire tournant"), cause(REBUT, "40")],
        )

        assert posees == 2
        for article in (A, B):
            assert _causes(ctx, campaign, article) == [
                cause(TRANSFERT, "60", "inventaire tournant"), cause(REBUT, "40"),
            ]
        assert _causes(ctx, campaign, C) == []

    def test_un_commentaire_vide_garde_celui_de_l_ecart(self, service, ctx, campaign):
        service.save(campaign, item_number=A, cause_code=RECEPTION, comment="constat A")
        service.save_many(
            campaign, item_numbers=[A], causes=[cause(TRANSFERT), cause(REBUT)]
        )

        assert _causes(ctx, campaign)[0] == cause(TRANSFERT, None, "constat A")

    def test_au_rang_suivant_il_n_est_garde_que_pour_la_meme_cause(
        self, service, ctx, campaign
    ):
        """Recopier sur une cause le commentaire écrit pour une autre lui
        ferait dire ce qu'elle n'a pas dit."""
        service.save(
            campaign, item_number=A,
            causes=[cause(TRANSFERT, None, "un"), cause(REBUT, None, "deux")],
        )
        service.save(
            campaign, item_number=B,
            causes=[cause(TRANSFERT, None, "un"), cause(AUTRE, None, "autre chose")],
        )
        service.save_many(
            campaign, item_numbers=[A, B], causes=[cause(TRANSFERT), cause(REBUT)]
        )

        assert _causes(ctx, campaign, A)[1] == cause(REBUT, None, "deux")
        assert _causes(ctx, campaign, B)[1] == cause(REBUT)

    def test_un_commentaire_donne_remplace(self, service, ctx, campaign):
        service.save(campaign, item_number=A, cause_code=RECEPTION, comment="ancien")
        service.save_many(
            campaign, item_numbers=[A], causes=[cause(TRANSFERT, None, "nouveau")]
        )

        assert _causes(ctx, campaign) == [cause(TRANSFERT, None, "nouveau")]

    def test_le_lot_laisse_une_seule_trace(self, service, ctx, campaign):
        service.save_many(
            campaign, item_numbers=[A, B, C],
            causes=[cause(TRANSFERT), cause(REBUT)],
        )

        traces = ctx.audit.list(campaign.id, entity_type="variance_analysis")
        assert len(traces) == 1
        assert traces[0].summary == "3 écart(s) : cause 3 + 7 affectée en lot"


# =============================================================================
# Le référentiel
# =============================================================================
@pytest.mark.postgres
class TestLeReferentielSAllonge:
    def test_une_cause_ajoutee_se_propose_aussitot(self, service, campaign):
        code = _code_neuf()
        service.create_cause(
            campaign, code=code, label="Écart de pesée", family="Mesure",
            description="Balance non étalonnée",
        )

        ajoutee = next(c for c in service.causes() if c.code == code)
        assert (ajoutee.label, ajoutee.family, ajoutee.description) == (
            "Écart de pesée", "Mesure", "Balance non étalonnée",
        )
        assert ajoutee.active is True

    def test_et_s_affecte_a_un_ecart(self, service, ctx, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Écart de pesée")
        service.save(campaign, item_number=A, causes=[cause(code, "100")])

        assert _causes(ctx, campaign) == [cause(code, "100")]

    @pytest.mark.parametrize("statut", list(CampaignStatus))
    def test_a_toute_phase(self, service, campaign, statut):
        """Ajouter une cause ne change aucun chiffre : aucune phase ne la ferme,
        clôture comprise — c'est là qu'on prépare la campagne suivante."""
        code = _code_neuf()
        service.create_cause(
            _campagne(campaign.id, statut), code=code, label=f"Cause en {statut}"
        )

        assert any(c.code == code for c in service.causes())

    @pytest.mark.parametrize("statut", list(CampaignStatus))
    def test_et_se_corrige_a_toute_phase(self, service, campaign, statut):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Avant")
        service.update_cause(_campagne(campaign.id, statut), code, label="Après")

        assert next(c for c in service.causes() if c.code == code).label == "Après"

    def test_les_causes_d_origine_sont_toujours_la(self, service):
        origine = {c.code for c in service.causes() if c.is_builtin}
        assert origine == {str(n) for n in range(1, 14)} | {"99"}

    def test_une_cause_ajoutee_n_est_pas_d_origine(self, service, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Ajoutée")

        assert next(c for c in service.causes() if c.code == code).is_builtin is False

    def test_un_code_deja_pris_est_refuse(self, service, campaign):
        with pytest.raises(ConflictError, match="existe déjà"):
            service.create_cause(campaign, code=AUTRE, label="Doublon")

        assert next(c for c in service.causes() if c.code == AUTRE).label != "Doublon"

    def test_le_depot_lui_meme_n_ecrase_rien(self, ctx, service):
        """La seconde barrière, pour deux créations qui se croiseraient : créer
        un code pris ne doit pas renommer la cause que des écarts citent déjà."""
        avant = next(c for c in service.causes() if c.code == AUTRE)

        creee = ctx.analysis.create_cause(
            AssignableCause(code=AUTRE, label="Écrasée"), actor="test"
        )

        assert creee is False
        assert next(c for c in service.causes() if c.code == AUTRE) == avant

    def test_meme_a_la_casse_pres(self, service, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Première")

        with pytest.raises(ConflictError):
            service.create_cause(campaign, code=code.lower(), label="Seconde")

    @pytest.mark.parametrize(
        "code", ["", "  ", "a b", "trop-long-pour-un-code", "x" * 13, "é1", "-1"]
    )
    def test_un_code_illisible_est_refuse(self, service, campaign, code):
        with pytest.raises(ValidationError, match="1 à 12 caractères"):
            service.create_cause(campaign, code=code, label="Libellé")

    @pytest.mark.parametrize("code", ["14", "QUAL", "a.b_c-1", "x" * 12])
    def test_un_code_court_et_sans_espace_passe(self, service, campaign, code):
        if any(c.code.lower() == code.lower() for c in service.causes(include_inactive=True)):
            pytest.skip("code déjà créé par un passage précédent du contrôle")
        assert service.create_cause(campaign, code=code, label="Libellé").code == code

    def test_le_libelle_est_obligatoire(self, service, campaign):
        with pytest.raises(ValidationError, match="libellé"):
            service.create_cause(campaign, code=_code_neuf(), label="   ")

    def test_les_blancs_autour_sont_retires(self, service, campaign):
        code = _code_neuf()
        creee = service.create_cause(
            campaign, code=f" {code} ", label="  Pesée  ", family=" Mesure ",
        )
        assert (creee.code, creee.label, creee.family) == (code, "Pesée", "Mesure")

    def test_un_lecteur_ne_peut_rien_ajouter(self, db, campaign):
        from inventory.services.cause_service import CauseService

        passant = CauseService(_contexte(db, "passant@usine.fr"))
        code = _code_neuf()
        with pytest.raises(PermissionDeniedError):
            passant.create_cause(campaign, code=code, label="Intrus")

        assert all(c.code != code for c in passant.causes(include_inactive=True))

    def test_ni_rien_corriger(self, db, campaign):
        from inventory.services.cause_service import CauseService

        passant = CauseService(_contexte(db, "passant@usine.fr"))
        with pytest.raises(PermissionDeniedError):
            passant.update_cause(campaign, AUTRE, label="Détourné")

        assert next(c for c in passant.causes() if c.code == AUTRE).label != "Détourné"

    def test_l_ajout_laisse_une_trace(self, service, ctx, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Écart de pesée")

        trace = ctx.audit.list(campaign.id, entity_type="assignable_cause")[0]
        assert trace.entity_id == code
        assert trace.summary == f"Cause ajoutée au référentiel : {code} — Écart de pesée"


@pytest.mark.postgres
class TestLeRangDUneCauseNouvelle:
    def test_un_code_numerique_se_range_a_sa_valeur(self):
        from inventory.services.cause_service import _next_order

        assert _next_order("14", []) == 14

    def test_un_autre_va_juste_avant_le_dernier_recours(self, service):
        from inventory.services.cause_service import _next_order

        existantes = [
            AssignableCause(code="1", label="a", display_order=1),
            AssignableCause(code="13", label="b", display_order=13),
            AssignableCause(code="99", label="c", display_order=99),
        ]
        assert _next_order("QUAL", existantes) == 14

    def test_autre_a_qualifier_reste_en_fin_de_liste(self, service, campaign):
        service.create_cause(campaign, code=_code_neuf(), label="Nouvelle")

        assert service.causes()[-1].code == AUTRE

    def test_un_rang_donne_est_respecte(self, service, campaign):
        code = _code_neuf()
        creee = service.create_cause(
            campaign, code=code, label="Tout en haut", display_order=0
        )
        assert creee.display_order == 0
        assert service.causes()[0].code == code


@pytest.mark.postgres
class TestCorrigerOuRetirerUneCause:
    def test_seul_ce_qui_est_donne_change(self, service, campaign):
        code = _code_neuf()
        service.create_cause(
            campaign, code=code, label="Avant", family="Famille",
            description="Description",
        )
        corrigee = service.update_cause(campaign, code, label="Après")

        assert (corrigee.label, corrigee.family, corrigee.description) == (
            "Après", "Famille", "Description",
        )
        relue = next(c for c in service.causes() if c.code == code)
        assert relue == corrigee

    def test_un_libelle_vide_est_refuse(self, service, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Avant")

        with pytest.raises(ValidationError, match="libellé"):
            service.update_cause(campaign, code, label="  ")
        assert next(c for c in service.causes() if c.code == code).label == "Avant"

    def test_une_cause_inconnue_est_introuvable(self, service, campaign):
        with pytest.raises(NotFoundError):
            service.update_cause(campaign, "INCONNUE", label="Fantôme")

    def test_une_cause_desactivee_ne_se_propose_plus(self, service, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Éphémère")
        service.update_cause(campaign, code, active=False)

        assert all(c.code != code for c in service.causes())

    def test_mais_l_ecran_de_parametrage_la_voit_encore(self, service, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Éphémère")
        service.update_cause(campaign, code, active=False)

        retiree = next(
            c for c in service.causes(include_inactive=True) if c.code == code
        )
        assert retiree.active is False

    def test_elle_ne_quitte_aucun_ecart(self, service, ctx, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Éphémère")
        service.save(campaign, item_number=A, causes=[cause(code, None, "posée")])
        service.update_cause(campaign, code, active=False)

        assert _causes(ctx, campaign) == [cause(code, None, "posée")]

    def test_et_l_ecart_qui_la_porte_se_reenregistre(self, service, ctx, campaign):
        """On ne force personne à changer de cause pour corriger un commentaire."""
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Éphémère")
        service.save(campaign, item_number=A, causes=[cause(code)])
        service.update_cause(campaign, code, active=False)

        service.save(
            campaign, item_number=A,
            causes=[cause(code, "40", "corrigé"), cause(REBUT)],
        )
        assert _causes(ctx, campaign)[0] == cause(code, "40", "corrigé")

    def test_elle_se_reactive(self, service, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Éphémère")
        service.update_cause(campaign, code, active=False)
        service.update_cause(campaign, code, active=True)

        assert any(c.code == code for c in service.causes())

    def test_la_trace_dit_ce_qui_s_est_passe(self, service, ctx, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Avant")
        service.update_cause(campaign, code, label="Après")
        service.update_cause(campaign, code, active=False)
        service.update_cause(campaign, code, active=True)

        resumes = [
            t.summary
            for t in ctx.audit.list(campaign.id, entity_type="assignable_cause")
            if t.entity_id == code
        ]
        assert sorted(resumes) == sorted([
            f"Cause ajoutée au référentiel : {code} — Avant",
            f"Cause {code} modifiée : Après",
            f"Cause {code} désactivée",
            f"Cause {code} réactivée",
        ])

    def test_une_cause_d_origine_se_reformule_sans_perdre_son_rang(
        self, service, campaign
    ):
        avant = next(c for c in service.causes() if c.code == BACKFLUSH)
        try:
            apres = service.update_cause(campaign, BACKFLUSH, label="Backflush (site)")
            assert apres.is_builtin is True
            assert apres.display_order == avant.display_order
        finally:
            service.update_cause(campaign, BACKFLUSH, label=avant.label)


# =============================================================================
# La reprise, et le retour en arrière
# =============================================================================
@pytest.mark.postgres
class TestLaReprise:
    def _rejouer(self, db) -> None:
        with db.transaction() as conn:
            conn.execute(MIGRATION.read_text(encoding="utf-8"))

    def _ancienne_ligne(self, db, campaign, article, code, commentaire) -> None:
        """Une cause posée avant la migration : rien dans `variance_cause`."""
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO variance_analysis (id, campaign_id, item_number, "
                "cause_code, comment, updated_by) VALUES (%s, %s, %s, %s, %s, 'avant')",
                (str(uuid.uuid4()), campaign.id, article, code, commentaire),
            )

    def test_une_cause_deja_posee_devient_la_premiere(self, db, ctx, campaign):
        self._ancienne_ligne(db, campaign, A, TRANSFERT, "bac B")
        assert _lignes(db, campaign) == []

        self._rejouer(db)

        assert _lignes(db, campaign) == [(1, TRANSFERT, "bac B", None)]
        assert _causes(ctx, campaign) == [cause(TRANSFERT, None, "bac B")]

    def test_un_ecart_sans_cause_n_en_recoit_pas(self, db, campaign):
        self._ancienne_ligne(db, campaign, A, None, "constat seul")

        self._rejouer(db)

        assert _lignes(db, campaign) == []

    def test_rejouer_n_ecrase_pas_ce_qui_a_ete_saisi_depuis(
        self, db, service, ctx, campaign
    ):
        service.save(campaign, item_number=A, causes=TROIS)

        self._rejouer(db)
        self._rejouer(db)

        assert _causes(ctx, campaign) == TROIS

    def test_ni_ne_requalifie_une_cause_ajoutee(self, db, service, campaign):
        code = _code_neuf()
        service.create_cause(campaign, code=code, label="Ajoutée")

        self._rejouer(db)

        ajoutee = next(c for c in service.causes() if c.code == code)
        assert ajoutee.is_builtin is False


@pytest.mark.postgres
class TestUnPointDeRestaurationLesRamene:
    def test_les_causes_reviennent_avec_le_reste(self, db, service, ctx, campaign):
        from inventory.domain.snapshots import SNAPSHOT_TABLES, CheckpointPolicy
        from inventory.services.snapshot_service import SnapshotService

        assert "variance_cause" in {t.name for t in SNAPSHOT_TABLES}

        points = SnapshotService(ctx)
        en_base = ctx.campaigns.get(campaign.id)
        service.save(en_base, item_number=A, causes=TROIS)
        point = points.checkpoint(
            en_base, reason="Avant : une étape", policy=CheckpointPolicy.STEP
        )
        assert point is not None

        service.save(en_base, item_number=A, causes=[cause(RECEPTION, "100", "erreur")])
        service.save(en_base, item_number=B, causes=[cause(REBUT)])
        points.restore(en_base, point)

        assert _causes(ctx, campaign, A) == TROIS
        assert _causes(ctx, campaign, B) == []

    def test_le_referentiel_lui_n_est_pas_ramene_en_arriere(
        self, db, service, ctx, campaign
    ):
        """Il est de site : revenir en arrière sur une campagne ne doit pas
        retirer une cause que les autres campagnes emploient déjà."""
        from inventory.domain.snapshots import CheckpointPolicy
        from inventory.services.snapshot_service import SnapshotService

        points = SnapshotService(ctx)
        en_base = ctx.campaigns.get(campaign.id)
        point = points.checkpoint(
            en_base, reason="Avant : une étape", policy=CheckpointPolicy.STEP
        )
        code = _code_neuf()
        service.create_cause(en_base, code=code, label="Ajoutée après le point")
        service.save(en_base, item_number=A, causes=[cause(code)])

        points.restore(en_base, point)

        assert any(c.code == code for c in service.causes())
        assert _causes(ctx, campaign) == []


# =============================================================================
# Ce qui sort de l'application
# =============================================================================
class TestLExportPorteLaRepartition:
    LIGNE: ClassVar[dict] = {
        "causeCode": TRANSFERT,
        "comment": "transfert non saisi",
        "causes": [
            {"causeCode": TRANSFERT, "comment": "transfert non saisi", "sharePct": 60.0},
            {"causeCode": REBUT, "comment": "rebut du 12", "sharePct": None},
        ],
    }

    def test_toutes_les_causes_tiennent_dans_une_colonne(self):
        from inventory.services.report_service import causes_detail

        assert causes_detail(self.LIGNE) == (
            "3 (60 %) : transfert non saisi ; 7 : rebut du 12"
        )

    def test_une_ligne_sans_cause_laisse_la_cellule_vide(self):
        from inventory.services.report_service import causes_detail

        assert causes_detail({"causeCode": None, "comment": ""}) == ""
        assert causes_detail({"causes": []}) == ""

    @pytest.mark.parametrize("par_emplacement", [False, True])
    def test_la_colonne_vient_en_dernier(self, par_emplacement):
        """« Cause » et « Commentaire » restent là où tous les fichiers déjà
        produits les ont : deux campagnes se comparent colonne à colonne."""
        from inventory.services.report_service import (
            CAUSES_COLUMN,
            variance_columns,
        )

        colonnes = variance_columns(by_location=par_emplacement)
        assert colonnes[-3:] == ["Cause", "Commentaire", CAUSES_COLUMN]
        assert CAUSES_COLUMN == "Répartition des causes"

    def test_le_classeur_du_dossier_la_porte_aussi(self):
        source = (
            RACINE / "app" / "inventory" / "services" / "report_service.py"
        ).read_text(encoding="utf-8")
        dossier = source[source.index("# -- variances by item"):]
        dossier = dossier[: dossier.index("# -- variances by location")]

        assert "causes_detail(v)," in dossier
        assert '"Matériel", CAUSES_COLUMN,' in dossier


class TestLaPublicationPorteLaRepartition:
    @pytest.fixture(scope="class")
    def publish(self):
        import importlib.util
        import sys

        chemin = RACINE / "jobs" / "publish_campaign_to_delta.py"
        sys.path.insert(0, str(chemin.parent))
        try:
            spec = importlib.util.spec_from_file_location("publish_causes", chemin)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(str(chemin.parent))
        return module

    @pytest.fixture(scope="class")
    def ddl(self) -> str:
        texte = (RACINE / "sql" / "00_unity_catalog.sql").read_text(encoding="utf-8")
        bloc = texte[texte.index("CREATE TABLE IF NOT EXISTS variance_cause ("):]
        return bloc[: bloc.index(";")]

    def test_la_table_est_publiee_avec_la_campagne(self, publish):
        assert "variance_cause" in publish.QUERIES
        assert "variance_cause" not in publish.REFERENTIAL

    def test_elle_est_bornee_a_la_campagne(self, publish):
        assert "v.campaign_id = %(campaign_id)s" in publish.QUERIES["variance_cause"]

    @pytest.mark.parametrize(
        "colonne",
        ["position", "cause_code", "cause_label", "cause_family", "comment",
         "share_pct"],
    )
    def test_chaque_colonne_part_et_arrive(self, publish, ddl, colonne):
        assert colonne in publish.QUERIES["variance_cause"]
        assert f"    {colonne} " in ddl

    def test_le_libelle_est_recopie_depuis_le_referentiel(self, publish):
        requete = publish.QUERIES["variance_cause"]
        assert "LEFT JOIN inventory.assignable_cause c ON c.code = v.cause_code" in requete
        assert "c.label  AS cause_label" in requete

    def test_la_part_garde_ses_decimales(self, ddl):
        assert "share_pct     DECIMAL(5,2)" in ddl

    def test_la_table_est_partitionnee_par_l_identifiant(self, ddl):
        assert "PARTITIONED BY (campaign_id)" in ddl

    def test_l_analyse_reste_a_une_ligne_par_article(self, publish):
        """La vue des écarts joint `variance_analysis` : y déplier les causes
        démultiplierait chaque écart qui en porte plusieurs."""
        assert "variance_cause" not in publish.QUERIES["variance_analysis"]
