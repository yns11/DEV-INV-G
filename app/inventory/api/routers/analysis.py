"""Analysis endpoints: variances, KPIs, controls, analytics, AI and adjustments."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from ...domain.models import CauseShare
from ...services import AnalysisService
from ...services.portfolio_service import portfolio_filter
from ..deps import CampaignDep, Ctx, analysis_service
from ..responses import AssignableCauseResponse
from ..schemas import (
    AdjustmentRowRequest,
    AnalysisRequest,
    BulkAnalysisRequest,
    CauseCreateRequest,
    CauseSharePayload,
    CauseUpdateRequest,
)

router = APIRouter(prefix="/campaigns/{campaign_id}/analysis", tags=["analyse"])

Service = Annotated[AnalysisService, Depends(analysis_service)]


@router.get("/kpis", summary="Indicateurs de la campagne")
def kpis(campaign: CampaignDep, service: Service) -> dict[str, Any]:
    """Headline figures.

    Three distinct reliability measures are returned, because they answer three
    different questions and conflating them is how a steering committee ends up
    with a number nobody can defend:

    * ``netReliabilityValue``   — offsets allowed (did we gain or lose overall?)
    * ``grossReliabilityValue`` — absolute errors (how much did we get wrong?)
    * ``ira``                   — share of records within tolerance (WMS standard)
    """
    return service.kpis(campaign).as_dict()


@router.get("/variances", summary="Liste des écarts")
def variances(
    campaign: CampaignDep,
    service: Service,
    ctx: Ctx,
    limit: Annotated[int, Query(ge=1, le=100_000)] = 200,
    material_only: Annotated[bool, Query(alias="materialOnly")] = False,
    granularity: Annotated[str, Query(pattern="^(item|item_location)$")] = "item",
    mine: Annotated[bool, Query()] = False,
) -> list[dict[str, Any]]:
    """The exception list.

    ``granularity=item`` is the financial view (a transfer between two bins is
    not a variance); ``item_location`` is the operational view (which bin to go
    and recount).
    """
    return service.top_variances(
        campaign, limit=limit, material_only=material_only, granularity=granularity,
        only_items=portfolio_filter(ctx, campaign, mine=mine),
    )


@router.get("/aggregate", summary="Écarts agrégés par dimension")
def aggregate(
    campaign: CampaignDep,
    service: Service,
    dimension: Annotated[str, Query()] = "item_type",
    limit: Annotated[int, Query(ge=1, le=5000)] = 200,
) -> list[dict[str, Any]]:
    return service.aggregate(campaign, dimension, limit=limit)


@router.get("/transfers", summary="Part de l'écart qui n'est qu'un transfert")
def transfers(
    campaign: CampaignDep,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> dict[str, Any]:
    """How much of the variance cancels out between two bins of one reference.

    A pallet moved from one location to another appears twice in the
    per-location view — short here, over there — and drags the IRA down without
    a single part having been lost. This endpoint measures that part, which is
    why the analysis screen opens on the per-reference reading rather than on
    the reference/location one.
    """
    return service.transfers(campaign, limit=limit)


@router.get("/pareto", summary="Courbe de Pareto des écarts")
def pareto(
    campaign: CampaignDep,
    service: Service,
    coverage: Annotated[float, Query(ge=0.1, le=1.0)] = 0.8,
) -> list[dict[str, Any]]:
    """The shortest article list covering *coverage* of the absolute variance."""
    return service.pareto(campaign, coverage=coverage)


@router.get("/controls", summary="Contrôles de cohérence")
def controls(campaign: CampaignDep, service: Service) -> dict[str, Any]:
    return service.controls(campaign)


@router.get("/breakdown/{item_number}", summary="D'où vient un chiffre")
def breakdown(
    campaign: CampaignDep,
    item_number: str,
    service: Service,
    aspect: Annotated[str, Query()] = "counted",
    warehouse_id: Annotated[str, Query(alias="warehouseId")] = "",
    location_id: Annotated[str, Query(alias="locationId")] = "",
    include_disabled: Annotated[bool, Query(alias="includeDisabled")] = False,
) -> dict[str, Any]:
    """The lines behind one figure, whichever figure it is.

    Only the WIP column could be explored; every other quantity had to be taken
    on trust. One endpoint, one shape — origin, place, detail, quantity, value —
    so a single dialog serves the consolidated journal, the variances, the root
    causes and the adjustments instead of four that would drift apart.
    """
    return service.breakdown(
        campaign,
        item_number,
        aspect,
        warehouse_id=warehouse_id,
        location_id=location_id,
        include_disabled=include_disabled,
    )


@router.get("/backflush", summary="Écart backflush de la campagne")
def backflush(
    campaign: CampaignDep,
    service: Service,
    ctx: Ctx,
    mine: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    """One line per article: what production explains, and what it does not.

    The period header travels with the rows rather than being fetched apart:
    a backflush figure without its bounds is not interpretable, and the two
    arriving in separate responses is how they end up disagreeing on screen.
    """
    return service.backflush(
        campaign, only_items=portfolio_filter(ctx, campaign, mine=mine)
    )


@router.get("/backflush/period", summary="Période proposée pour l'écart backflush")
def backflush_period(campaign: CampaignDep, service: Service) -> dict[str, str]:
    """A period the screen pre-fills, and that the user is free to change."""
    return service.suggested_backflush_period(campaign)


@router.get("/alerts", summary="Compteurs d'alertes pour la navigation")
def alerts(campaign: CampaignDep, service: Service) -> dict[str, int]:
    """How many *distinct* things are wrong, per screen.

    Distinct, not total: a control firing on four hundred articles is one thing
    to go and look at, and a badge reading « 400 » next to « Contrôles » says
    nothing except that the number is large. What the sidebar has to answer is
    "is there something here I have not seen?", and that is a count of controls.

    Its own endpoint rather than a field of the overview: computing it runs the
    whole control suite, and the overview is fetched on every screen of every
    page load.
    """
    return service.alert_counts(campaign)


@router.get("/analytics", summary="Analyses statistiques et machine learning")
def analytics(campaign: CampaignDep, service: Service) -> dict[str, Any]:
    """ABC/XYZ, Pareto, anomalies, clustering, recount priority, data forensics.

    Assembled in one call because every block shares the same reconciled frame;
    computing them separately would redo the reconciliation four times.
    """
    return service.analytics(campaign)


@router.get("/compare", summary="Comparer avec une campagne précédente")
def compare(
    campaign: CampaignDep,
    service: Service,
    other_campaign_id: Annotated[str, Query(alias="otherCampaignId")],
) -> dict[str, Any]:
    """Article-by-article comparison with a previous campaign.

    When the ERP movements between the two count dates are loaded, the
    bookkeeping identity ``book_now == book_then + movements`` is checked too,
    and the drift reported.
    """
    return service.compare(campaign, other_campaign_id)


@router.get("/causes", summary="Référentiel des causes standard")
def causes(
    campaign: CampaignDep,
    ctx: Ctx,
    include_inactive: Annotated[bool, Query(alias="includeInactive")] = False,
) -> list[dict[str, Any]]:
    """Les causes qu'on peut affecter à un écart.

    ``includeInactive=true`` rend aussi celles qu'on a désactivées : c'est la
    liste de l'écran de paramétrage, pas celle qu'on propose à l'affectation.
    """
    from ...services.cause_service import CauseService

    return [
        c.model_dump(mode="json")
        for c in CauseService(ctx).causes(include_inactive=include_inactive)
    ]


@router.post(
    "/causes",
    summary="Ajouter une cause au référentiel",
    responses={200: {"model": AssignableCauseResponse}},
)
def create_cause(
    campaign: CampaignDep, payload: CauseCreateRequest, ctx: Ctx
) -> dict[str, Any]:
    """Ouvert à **toute phase** : ajouter une cause ne change aucun chiffre.

    Le référentiel est commun à toutes les campagnes ; la campagne de l'URL ne
    sert qu'à dire qui a le droit d'écrire, et où tracer le geste.
    """
    from ...services.cause_service import CauseService

    return CauseService(ctx).create_cause(
        campaign,
        code=payload.code,
        label=payload.label,
        family=payload.family,
        description=payload.description,
        display_order=payload.display_order,
    ).model_dump(mode="json")


@router.put(
    "/causes/{code}",
    summary="Modifier une cause du référentiel",
    responses={200: {"model": AssignableCauseResponse}},
)
def update_cause(
    campaign: CampaignDep, code: str, payload: CauseUpdateRequest, ctx: Ctx
) -> dict[str, Any]:
    """Corriger un libellé, ou désactiver une cause pour ne plus la proposer.

    Une cause ne se supprime pas : des écarts la citent. Désactivée, elle reste
    lisible partout où elle a été posée.
    """
    from ...services.cause_service import CauseService

    return CauseService(ctx).update_cause(
        campaign,
        code,
        label=payload.label,
        family=payload.family,
        description=payload.description,
        display_order=payload.display_order,
        active=payload.active,
    ).model_dump(mode="json")


@router.get("/cause-split", summary="Répartition des écarts par cause")
def cause_split(campaign: CampaignDep, service: Service) -> dict[str, Any]:
    """Variance value by assigned root cause, unassigned share included."""
    return service.cause_split(campaign)


@router.post("/variances/causes", summary="Affecter une cause à un lot d'écarts")
def save_analyses(
    campaign: CampaignDep, payload: BulkAnalysisRequest, ctx: Ctx
) -> dict[str, int]:
    """Vingt lignes, une cause, une transaction.

    Vingt appels donneraient vingt transactions, vingt lignes d'audit et un
    échec possible au douzième — la moitié du lot posée, l'autre non, et rien
    pour dire où ça s'est arrêté.
    """
    from ...services.cause_service import CauseService

    return {
        "updated": CauseService(ctx).save_many(
            campaign,
            item_numbers=payload.item_numbers,
            cause_code=payload.cause_code,
            comment=payload.comment,
            causes=_shares(payload.causes),
        )
    }


@router.put("/variances/{item_number}", summary="Affecter une cause à un écart")
def save_analysis(
    campaign: CampaignDep,
    item_number: str,
    payload: AnalysisRequest,
    ctx: Ctx,
) -> dict[str, Any]:
    from ...services.cause_service import CauseService

    analysis = CauseService(ctx).save(
        campaign,
        item_number=item_number,
        cause_code=payload.cause_code,
        comment=payload.comment,
        accepted=payload.accepted,
        causes=_shares(payload.causes),
    )
    return analysis.model_dump(mode="json")


def _shares(payload: list[CauseSharePayload] | None) -> list[CauseShare] | None:
    """Les causes reçues, dans la forme du domaine.

    ``None`` reste ``None`` : une liste absente et une liste vide ne veulent pas
    dire la même chose — voir :meth:`CauseService.save`.
    """
    if payload is None:
        return None
    return [
        CauseShare(cause_code=c.cause_code, comment=c.comment, share_pct=c.share_pct)
        for c in payload
    ]


# --------------------------------------------------------------------------- #
# AI
# --------------------------------------------------------------------------- #

@router.post("/ai/suggest-causes", summary="Proposer des causes par IA")
def suggest_causes(
    campaign: CampaignDep,
    service: Service,
    max_items: Annotated[int, Query(ge=1, le=100, alias="maxItems")] = 40,
) -> dict[str, int]:
    """Propose a root cause for the largest variances.

    Proposals are stored beside the human decision, never instead of it: an
    analyst still has to accept one for it to become the campaign's answer.
    """
    return {"suggestions": service.suggest_causes(campaign, max_items=max_items)}


@router.get("/ai/summary", summary="Synthèse IA de la campagne")
def ai_summary(campaign: CampaignDep, service: Service) -> dict[str, str]:
    """A directors'-committee narrative grounded in the computed figures."""
    return {"markdown": service.narrative(campaign)}


@router.get("/ai/explain/{item_number}", summary="Expliquer un écart")
def explain(
    campaign: CampaignDep, item_number: str, service: Service
) -> dict[str, Any]:
    return service.explain(campaign, item_number.strip().upper())


# --------------------------------------------------------------------------- #
# Adjustments
# --------------------------------------------------------------------------- #

@router.get("/adjustments", summary="Mouvements et ajustements")
def list_adjustments(
    campaign: CampaignDep,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=50_000)] = 1000,
) -> list[dict[str, Any]]:
    return [
        {
            **a.model_dump(mode="json"),
            "qty": float(a.qty),
            "value": float(a.value),
        }
        for a in service.adjustments(campaign, limit=limit)
    ]


@router.put("/adjustments", summary="Créer ou modifier des ajustements")
def upsert_adjustments(
    campaign: CampaignDep, rows: list[AdjustmentRowRequest], service: Service
) -> dict[str, int]:
    """Créer ou modifier des ajustements saisis à la main."""
    return service.upsert_adjustments(campaign, rows)


@router.delete("/adjustments/{line_id}", summary="Supprimer un ajustement")
def delete_adjustment(
    campaign: CampaignDep, line_id: str, service: Service
) -> dict[str, bool]:
    service.delete_adjustment(campaign, line_id)
    return {"deleted": True}
