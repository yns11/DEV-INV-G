"""Les points de restauration d'une campagne : les lire, en poser, y revenir."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from ...services.snapshot_service import SnapshotService
from ..deps import CampaignDep, snapshot_service
from ..responses import DeletedResponse, SnapshotResponse, SnapshotRestoredResponse
from ..schemas import SnapshotCreateRequest

router = APIRouter(
    prefix="/campaigns/{campaign_id}/snapshots", tags=["points de restauration"]
)

Service = Annotated[SnapshotService, Depends(snapshot_service)]


@router.get(
    "",
    summary="Points de restauration de la campagne",
    responses={200: {"model": list[SnapshotResponse]}},
)
def list_snapshots(campaign: CampaignDep, service: Service) -> list[dict[str, Any]]:
    """Du plus récent au plus ancien.

    Un point est l'état complet de la campagne, pris **avant** l'étape que son
    libellé nomme. Y revenir remet la campagne exactement là — phase comprise.
    """
    return service.list(campaign)


@router.post(
    "",
    summary="Poser un point de restauration",
    responses={200: {"model": SnapshotResponse}},
)
def create_snapshot(
    campaign: CampaignDep, payload: SnapshotCreateRequest, service: Service
) -> dict[str, Any]:
    """Un repère posé à la main, avant un geste dont on n'est pas sûr."""
    return service.create(campaign, label=payload.label)


@router.post(
    "/{snapshot_id}/restore",
    summary="Revenir à un point de restauration",
    responses={200: {"model": SnapshotRestoredResponse}},
)
def restore_snapshot(
    campaign: CampaignDep, snapshot_id: str, service: Service
) -> dict[str, Any]:
    """Ramène la campagne à l'état du point — phase, référentiels, comptages.

    Réservé au propriétaire. Un point est pris juste avant, de sorte que la
    restauration elle-même se défait.
    """
    return service.restore(campaign, snapshot_id)


@router.delete(
    "/{snapshot_id}",
    summary="Supprimer un point de restauration",
    responses={200: {"model": DeletedResponse}},
)
def delete_snapshot(
    campaign: CampaignDep, snapshot_id: str, service: Service
) -> dict[str, bool]:
    service.delete(campaign, snapshot_id)
    return {"deleted": True}
