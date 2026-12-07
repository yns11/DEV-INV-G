"""Les points de restauration d'une campagne : les prendre, y revenir.

L'application n'avait aucun retour en arrière. Ce service en donne un, et un
seul : **l'état complet de la campagne**, pris avant chaque étape. Pas un
journal de modifications qu'il faudrait rejouer à l'envers — une ligne mise à
jour en place ne garde pas son image d'avant, et la reconstruire table par table
serait vingt-huit façons de se tromper. Un état entier se remet d'un bloc, et ce
qu'on y trouve est exactement ce qui était là.

Ce que cela couvre que le rejeu d'un fichier ne couvrait pas : un collage, une
saisie, une lecture ERP, un changement de phase, une suppression. La source de
la donnée ne compte pas — c'est l'état qui est gardé, pas le geste.

Trois règles
------------
**Un point avant, jamais après.** Le libellé dit ce qu'on s'apprêtait à faire :
c'est ce qu'on cherche dans la liste, et c'est tout ce qu'on sait à ce moment.

**Deux états identiques ne font pas deux points.** Un import refusé, une saisie
qui ne change rien : le point existant est simplement redaté et ré-étiqueté. La
liste ne montre donc que des états réellement différents.

**Une restauration se défait.** Elle prend elle-même un point juste avant, de
sorte qu'« annuler la restauration » est une restauration comme une autre.

Ce qui ne revient pas
---------------------
La piste d'audit — elle garde tout, restauration comprise. Les pièces archivées,
qui sont des preuves. Ce qui a été publié vers Unity Catalog, qui n'est plus
dans cette base.
"""

from __future__ import annotations

import logging
from typing import Any

from ..db import new_id
from ..domain.access import ADMINISTRATORS
from ..domain.enums import AuditAction, CampaignStatus
from ..domain.models import Campaign
from ..domain.snapshots import (
    EDIT_INTERVAL,
    KEEP_AUTOMATIC,
    KEEP_MANUAL,
    CheckpointPolicy,
    SnapshotKind,
)
from ..errors import NotFoundError, PermissionDeniedError, ValidationError
from .context import ServiceContext, utcnow

__all__ = ["SnapshotService"]

logger = logging.getLogger(__name__)


class _UnchangedError(Exception):
    """L'état pris est celui du dernier point : la transaction est annulée."""


class SnapshotService:
    """Points de restauration d'une campagne."""

    def __init__(self, ctx: ServiceContext) -> None:
        self.ctx = ctx

    # ---------------------------------------------------------------- lecture

    def list(self, campaign: Campaign) -> list[dict[str, Any]]:
        """Les points de la campagne, du plus récent au plus ancien."""
        return [_payload(row) for row in self.ctx.snapshots.list(campaign.id)]

    # ------------------------------------------------------------------ prise

    def checkpoint(
        self, campaign: Campaign, *, reason: str, policy: CheckpointPolicy
    ) -> str | None:
        """Prendre un point avant un geste. Rend son identifiant, ou ``None``.

        Appelé avant **chaque** écriture sur une campagne. Il ne lève jamais :
        un point qui échoue ne doit pas empêcher un import le jour J. L'échec
        est journalisé, et la liste des points dit de toute façon ce qui existe.

        Rien n'est pris pour qui ne peut pas écrire — sa requête sera refusée,
        et un lecteur n'a pas à remplir la liste — ni sur une campagne
        clôturée, où plus rien de ce que le point garde ne bouge.
        """
        if policy is CheckpointPolicy.NONE:
            return None
        ctx = self.ctx
        try:
            if campaign.status is CampaignStatus.CLOSED:
                return None
            if not ctx.role(campaign).may_write:
                return None
            if policy is CheckpointPolicy.EDIT and self._recent(campaign):
                return None
            return self._take(campaign, kind=SnapshotKind.AUTO, reason=reason)
        except Exception:
            logger.exception(
                "Point de restauration non pris pour la campagne %s (%s)",
                campaign.code, reason,
            )
            return None

    def create(self, campaign: Campaign, *, label: str = "") -> dict[str, Any]:
        """Prendre un point à la demande, depuis l'écran."""
        ctx = self.ctx
        ctx.require_write(campaign)
        reason = label.strip() or "Point de restauration manuel"
        snapshot_id = self._take(
            campaign, kind=SnapshotKind.MANUAL, reason=reason, force=True
        )
        row = ctx.snapshots.get(campaign.id, snapshot_id or "")
        if row is None:  # pragma: no cover - défensif
            raise NotFoundError("Le point de restauration n'a pas été créé.")
        ctx.record(
            campaign_id=campaign.id,
            action=AuditAction.CREATE,
            entity_type="campaign_snapshot",
            entity_id=str(row["id"]),
            summary=f"Point de restauration créé : {reason}",
        )
        return _payload(row)

    def _recent(self, campaign: Campaign) -> bool:
        """Un point a-t-il été pris il y a moins de :data:`EDIT_INTERVAL` ?"""
        latest = self.ctx.snapshots.latest(campaign.id)
        return latest is not None and utcnow() - latest["created_at"] < EDIT_INTERVAL

    def _take(
        self,
        campaign: Campaign,
        *,
        kind: SnapshotKind,
        reason: str,
        force: bool = False,
    ) -> str | None:
        """Prendre l'état, sauf s'il est déjà celui du dernier point.

        :param force: garder le point même si l'état n'a pas bougé. Un point
            demandé à la main est un repère que quelqu'un a voulu poser ici ;
            le lui refuser parce qu'un point automatique dit la même chose
            serait répondre à côté.
        """
        ctx = self.ctx
        snapshot_id = new_id()
        latest = ctx.snapshots.latest(campaign.id)
        try:
            with ctx.db.transaction() as conn:
                taken = ctx.snapshots.capture(
                    campaign.id,
                    snapshot_id=snapshot_id,
                    actor=ctx.actor,
                    kind=kind,
                    reason=reason,
                    conn=conn,
                )
                if (
                    not force
                    and latest is not None
                    and latest["signature"] == taken["signature"]
                ):
                    raise _UnchangedError
        except _UnchangedError:
            # Le geste que le dernier point annonçait n'a rien changé : c'est
            # celui-ci qu'il précède désormais. Un point posé à la main garde
            # son libellé — c'est un repère, pas une annonce.
            assert latest is not None
            if latest["kind"] != str(SnapshotKind.MANUAL):
                ctx.snapshots.relabel(
                    str(latest["id"]), reason=reason, actor=ctx.actor
                )
            return str(latest["id"])
        ctx.snapshots.prune(
            campaign.id, keep_automatic=KEEP_AUTOMATIC, keep_manual=KEEP_MANUAL
        )
        return snapshot_id

    # ----------------------------------------------------------- restauration

    def restore(self, campaign: Campaign, snapshot_id: str) -> dict[str, Any]:
        """Ramener la campagne à l'état d'un point.

        Réservé au propriétaire : c'est le geste le plus lourd de l'application,
        et il porte sur la campagne entière — phase comprise. Il **passe outre
        la barrière de phase**, et c'est son objet : revenir du comptage à la
        préparation, de l'analyse au comptage, est précisément ce que le cycle
        de vie interdit et ce que ce geste permet.

        Une campagne **clôturée** ne se restaure que par un administrateur de
        l'application. La clôture rend le dossier immuable ; la lever est une
        décision qui dépasse celui qui mène la campagne.
        """
        ctx = self.ctx
        ctx.require_owner(campaign, "revenir à un point de restauration")
        if (
            campaign.status is CampaignStatus.CLOSED
            and (ctx.actor or "").strip().lower() not in ADMINISTRATORS
        ):
            raise PermissionDeniedError(
                f"La campagne {campaign.code} est clôturée : son dossier est "
                "immuable. Seul un administrateur de l'application peut la "
                "ramener à un état antérieur.",
                campaignId=campaign.id,
            )
        target = ctx.snapshots.get(campaign.id, snapshot_id)
        if target is None:
            raise NotFoundError(
                "Point de restauration introuvable dans cette campagne.",
                snapshotId=snapshot_id,
            )
        if not target["row_count"] and not target["campaign_row"]:
            raise ValidationError(  # pragma: no cover - défensif
                "Ce point de restauration est vide : il ne peut pas être remis."
            )

        # Le point qui rend la restauration réversible. Pris hors de la
        # transaction de restauration : si celle-ci échoue, il reste — et il
        # n'y a alors rien à défaire, ce qui ne le rend pas faux.
        undo = self._take(
            campaign,
            kind=SnapshotKind.BEFORE_RESTORE,
            reason=f"Avant : retour au point « {target['reason']} »",
            force=True,
        )
        with ctx.db.transaction() as conn:
            restored = ctx.snapshots.restore(campaign.id, snapshot_id, conn=conn)
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.RESTORE,
                entity_type="campaign_snapshot",
                entity_id=snapshot_id,
                summary=f"Campagne ramenée au point « {target['reason']} »",
                before={
                    "status": str(campaign.status),
                    "undoSnapshotId": undo,
                },
                after={
                    "status": target["campaign_status"],
                    "snapshotId": snapshot_id,
                    "snapshotTakenAt": target["created_at"].isoformat(),
                    "rows": sum(restored.values()),
                    "tables": {k: v for k, v in restored.items() if v},
                },
                conn=conn,
            )
        # Tout ce que le contexte tenait de la campagne est périmé : la phase,
        # les décomptes, et les gestionnaires — donc le rôle.
        ctx.forget_progress(campaign.id)
        ctx._roles.pop(campaign.id, None)
        return {
            "snapshotId": snapshot_id,
            "undoSnapshotId": undo,
            "status": target["campaign_status"],
            "rows": sum(restored.values()),
        }

    def delete(self, campaign: Campaign, snapshot_id: str) -> None:
        """Retirer un point, et les contenus qu'il était seul à citer."""
        ctx = self.ctx
        ctx.require_owner(campaign, "supprimer un point de restauration")
        with ctx.db.transaction() as conn:
            if not ctx.snapshots.delete(campaign.id, snapshot_id, conn=conn):
                raise NotFoundError(
                    "Point de restauration introuvable dans cette campagne.",
                    snapshotId=snapshot_id,
                )
            ctx.snapshots.collect_garbage(campaign.id, conn=conn)
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.DELETE,
                entity_type="campaign_snapshot",
                entity_id=snapshot_id,
                summary="Point de restauration supprimé",
                conn=conn,
            )


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    """Un point, tel que l'écran le lit."""
    return {
        "id": str(row["id"]),
        "createdAt": row["created_at"].isoformat(),
        "createdBy": row["created_by"],
        "kind": row["kind"],
        "reason": row["reason"],
        "campaignStatus": row["campaign_status"],
        "rowCount": int(row["row_count"]),
    }
