"""Counting-journal operations: progress, line edits, posting, book enforcement."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from ..db import new_id
from ..domain.controls import check_journals
from ..domain.enums import (
    AuditAction,
    CampaignStatus,
    DataSource,
    JournalStatus,
    LocationStatus,
)
from ..domain.journal_locations import journal_only_locations
from ..domain.models import (
    Campaign,
    CountJournalLine,
    LocationKey,
    erp_journal_numbers,
    seal_status,
)
from ..domain.variance import at_standard_price
from ..errors import ConflictError, NotFoundError, ValidationError
from .context import ServiceContext, utcnow
from .manager_service import Perimeter

log = logging.getLogger(__name__)

__all__ = ["CountingService"]


class CountingService:
    """Everything that happens to a counting journal during the counting phase."""

    def __init__(self, ctx: ServiceContext) -> None:
        self.ctx = ctx

    # ------------------------------------------------------------------ read

    def list_journals(
        self,
        campaign_id: str,
        *,
        status: JournalStatus | None = None,
        warehouse_id: str | None = None,
        perimeter: Perimeter | None = None,
    ) -> list[dict[str, Any]]:
        """Journals enriched with their line count and counted quantity.

        The enrichment is done with two queries, not one per journal: the
        counting screen shows every journal of the site at once and must stay
        responsive on the day of the inventory.

        :param perimeter: when given, only the journals whose warehouse belongs
            to that manager are returned. The filtering happens here, before the
            response is built: doing it in the browser would still send every
            journal of the site to every workstation.
        """
        ctx = self.ctx
        journals = ctx.journals.list(campaign_id, status=status, warehouse_id=warehouse_id)
        if perimeter is not None:
            journals = [
                j for j in journals if perimeter.covers_warehouse(j.warehouse_id)
            ]
        lines_by_journal = ctx.journals.lines_by_journal(campaign_id)
        locations = ctx.referentials.locations_by_key(campaign_id)
        # Une lecture pour toute la grille, et pas une par journal : le jour J
        # elle en affiche des centaines, et la question « cet emplacement
        # est-il déjà compté ? » ne doit pas coûter plus cher que sa réponse.
        drifting = {
            drift.key for drift in ctx.drifts.list(campaign_id) if drift.drift_qty != 0
        }

        out: list[dict[str, Any]] = []
        for journal in journals:
            lines = lines_by_journal.get(journal.id, [])
            location = locations.get(journal.key)
            out.append({
                **journal.model_dump(mode="json"),
                "lineCount": len(lines),
                "countedQty": float(sum((l.qty for l in lines), Decimal(0))),
                "overriddenLines": sum(1 for l in lines if l.is_overridden),
                # De quel document ERP vient ce comptage. Le numéro était déjà
                # sur chaque ligne et n'apparaissait nulle part : « quels
                # emplacements ont été comptés, et par quel journal ERP ? » est
                # pourtant la question du suivi d'avancement le jour J, et la
                # seule réponse était d'ouvrir les journaux un par un. Plusieurs
                # valeurs quand deux journaux ont alimenté l'emplacement — c'est
                # un fait, pas une anomalie, et le taire le cacherait.
                "erpJournalNumbers": erp_journal_numbers(lines),
                # Scellé sans dérive, scellé avec dérives, non scellé. Un
                # emplacement précompté a son comptage déjà fait, daté et figé,
                # et rien ne le disait dans cette grille : il y ressemblait à
                # un emplacement qui attend encore qu'on aille le compter.
                "sealStatus": str(seal_status(journal, drifting=drifting)),
                "locationType": str(location.type) if location else "UNKNOWN",
                "locationStatus": str(location.status) if location else "ACTIVE",
                "zone": location.zone if location else "",
            })
        return out

    def get_journal(self, campaign_id: str, journal_id: str) -> dict[str, Any]:
        ctx = self.ctx
        journal = ctx.journals.get(journal_id)
        if journal.campaign_id != campaign_id:
            raise NotFoundError("Journal introuvable dans cette campagne.")
        lines = ctx.journals.list_lines(journal_id)
        book = {
            (b.item_number): b
            # Même valorisation que partout ailleurs : prix standard × quantité.
            for b in at_standard_price(
                ctx.book_stock.list(campaign_id),
                ctx.referentials.items_by_number(campaign_id),
            )
            if b.warehouse_id == journal.warehouse_id
            and b.location_id == journal.location_id
        }
        enriched = []
        for line in lines:
            book_line = book.get(line.item_number)
            enriched.append({
                **line.model_dump(mode="json"),
                "qty": float(line.qty),
                "effectiveSource": str(line.effective_source),
                "isOverridden": line.is_overridden,
                "bookQty": float(book_line.qty) if book_line else 0.0,
                "varianceQty": float(line.qty - (book_line.qty if book_line else 0)),
            })
        # Book-stock articles that nobody counted are the ones that will be
        # written down to zero: they belong on this screen, not in a report
        # three weeks later.
        counted_items = {l.item_number for l in lines}
        missing = [
            {
                "itemNumber": b.item_number,
                "bookQty": float(b.qty),
                "unit": b.unit,
                "value": float(b.value),
            }
            for item_number, b in book.items()
            if item_number not in counted_items and b.qty != 0
        ]
        return {
            "journal": journal.model_dump(mode="json"),
            "lines": enriched,
            "notCounted": sorted(missing, key=lambda m: -abs(m["value"])),
        }

    def progress(self, campaign_id: str) -> dict[str, Any]:
        return self.ctx.journals.progress(campaign_id)

    def controls(self, campaign: Campaign) -> list[dict[str, Any]]:
        """Run the journal control suite for the counting dashboard."""
        ctx = self.ctx
        findings = check_journals(
            journals=ctx.journals.list(campaign.id),
            lines_by_journal=ctx.journals.lines_by_journal(campaign.id),
            items=ctx.referentials.items_by_number(campaign.id),
            locations=ctx.referentials.locations_by_key(campaign.id),
        )
        return [f.model_dump(mode="json") for f in findings]

    # ------------------------------------------------------------ line edits

    def upsert_line(
        self,
        campaign: Campaign,
        journal_id: str,
        *,
        line_id: str | None,
        item_number: str,
        qty: Decimal | None,
        unit: str = "PCE",
        comment: str = "",
        expected_version: int | None = None,
    ) -> CountJournalLine:
        """Create or correct one counted line.

        A manual value is written to ``qty_manual``, leaving ``qty_imported``
        untouched. That is what lets the ERP export be reloaded any number of
        times during the day without erasing what a human decided.
        """
        ctx = self.ctx
        ctx.guard(campaign, "count_journals")
        journal = ctx.journals.get(journal_id)
        if journal.campaign_id != campaign.id:
            raise NotFoundError("Journal introuvable dans cette campagne.")
        if journal.status is JournalStatus.POSTED:
            raise ConflictError(
                "Ce journal est posté : dépostez-le dans l'ERP puis rechargez "
                "l'export pour le corriger."
            )
        if qty is not None and qty < 0:
            raise ValidationError(
                "Une quantité comptée ne peut pas être négative.", qty=str(qty)
            )

        line = CountJournalLine(
            id=line_id or new_id(),
            journal_id=journal_id,
            campaign_id=campaign.id,
            item_number=item_number,
            qty_manual=qty,
            unit=unit,
            source=DataSource.MANUAL,
            comment=comment,
        )
        before = None
        if line_id:
            existing = next(
                (l for l in ctx.journals.list_lines(journal_id) if l.id == line_id), None
            )
            if existing is not None:
                before = existing.model_dump(mode="json")
                line.qty_imported = existing.qty_imported

        # La ligne et sa trace d'audit sont un seul acte : une saisie sans
        # trace ne se justifie pas devant un contrôle, et une trace sans saisie
        # décrit un comptage qui n'a pas eu lieu.
        with ctx.db.transaction() as conn:
            saved = ctx.journals.upsert_line(
                line, actor=ctx.actor, expected_version=expected_version, conn=conn
            )
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.UPDATE if line_id else AuditAction.CREATE,
                entity_type="count_journal_line",
                entity_id=saved.id,
                summary=(
                    f"{journal.key} — {item_number} : quantité manuelle "
                    f"{'effacée' if qty is None else qty}"
                ),
                before=before,
                after=saved.model_dump(mode="json"),
                conn=conn,
            )
        return saved

    def delete_line(self, campaign: Campaign, line_id: str) -> None:
        ctx = self.ctx
        ctx.guard(campaign, "count_journals")
        with ctx.db.transaction() as conn:
            ctx.journals.delete_line(campaign.id, line_id, actor=ctx.actor, conn=conn)
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.DELETE,
                entity_type="count_journal_line",
                entity_id=line_id,
                summary="Suppression logique d'une ligne de comptage",
                conn=conn,
            )

    # --------------------------------------------------------- status changes

    def set_status(
        self, campaign: Campaign, journal_ids: Sequence[str], status: JournalStatus
    ) -> int:
        """Change the status of a batch of journals."""
        ctx = self.ctx
        ctx.guard(campaign, "count_journals")
        if status in (JournalStatus.POSTED, JournalStatus.BOOK_ENFORCED):
            # Posting is what the ERP will be adjusted by. It must not happen
            # against a snapshot that can still move: the variance it settles
            # would not be reproducible the next day.
            ctx.guard(campaign, "post_journal")
        if status is JournalStatus.BOOK_ENFORCED:
            return self.enforce_book_stock(campaign, journal_ids)

        posted_at = utcnow() if status is JournalStatus.POSTED else None
        with ctx.db.transaction() as conn:
            count = ctx.journals.set_status(
                campaign.id, journal_ids, status, actor=ctx.actor,
                posted_at=posted_at, conn=conn,
            )
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.STATUS_CHANGE,
                entity_type="count_journal",
                summary=f"{count} journal(aux) passé(s) au statut {status}",
                after={"status": str(status), "journalIds": list(journal_ids)},
                conn=conn,
            )
        return count

    def enforce_book_stock(
        self, campaign: Campaign, journal_ids: Sequence[str]
    ) -> int:
        """Force selected journals to match the book stock exactly.

        Used for locations inventoried separately *before* the snapshot was
        taken (external warehouses, subcontractors, areas counted the previous
        week). Their counted quantity equals the book quantity by definition, so
        the variance is null by construction rather than by accident.

        The counted lines are materialised — not merely implied — so the audit
        trail shows what was posted and the analysis needs no special case.
        """
        ctx = self.ctx
        ctx.guard(campaign, "count_journals")
        ctx.guard(campaign, "post_journal")
        if not journal_ids:
            return 0

        book_lines = ctx.book_stock.list(campaign.id)
        by_key: dict[LocationKey, list] = {}
        for line in book_lines:
            by_key.setdefault(line.key, []).append(line)

        touched = 0
        with ctx.db.transaction() as conn:
            for journal_id in journal_ids:
                journal = ctx.journals.get(journal_id, conn=conn)
                if journal.campaign_id != campaign.id:
                    raise NotFoundError(
                        "Journal introuvable dans cette campagne.",
                        journalId=journal_id,
                    )
                lines = [
                    CountJournalLine(
                        id=new_id(),
                        journal_id=journal_id,
                        campaign_id=campaign.id,
                        item_number=b.item_number,
                        qty_manual=b.qty,
                        unit=b.unit,
                        source=DataSource.SYSTEM,
                        comment="Quantité forcée au stock ERP.",
                    )
                    for b in by_key.get(journal.key, [])
                ]
                ctx.journals.replace_lines_for_journal(
                    journal_id, campaign.id, lines, actor=ctx.actor, conn=conn
                )
                touched += 1

            ctx.journals.set_status(
                campaign.id, journal_ids, JournalStatus.BOOK_ENFORCED,
                actor=ctx.actor, posted_at=utcnow(), conn=conn,
            )
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.STATUS_CHANGE,
                entity_type="count_journal",
                summary=(
                    f"{touched} journal(aux) forcé(s) au stock ERP "
                    "(emplacement inventorié avant le snapshot)."
                ),
                after={"journalIds": list(journal_ids)},
                conn=conn,
            )
        return touched

    # ------------------------------------------------------------ suppression

    def delete_journals(
        self, campaign: Campaign, journal_ids: Sequence[str]
    ) -> dict[str, int]:
        """Supprimer le **comptage** de journaux : les vider, les remettre en attente.

        Le geste qui manquait pour défaire un chargement : un comptage arrivé
        par erreur — mauvais fichier, mauvais emplacement, journal posté trop
        tôt — restait dans l'avancement et dans les écarts, et la seule façon
        de s'en débarrasser était de désactiver son emplacement, ce qui est une
        autre décision.

        Le journal, lui, **reste** : ses lignes partent et il redevient « en
        attente », comme avant son premier comptage. C'est ce que dit le geste —
        « ce comptage n'a pas eu lieu », pas « cet emplacement n'est pas à
        compter » — et c'est ce que l'avancement doit montrer : cinquante-six
        journaux postés qu'on supprime sont cinquante-six journaux de plus à
        compter, pas cinquante-six de moins dans la liste. La première version
        les faisait disparaître, et le total des journaux baissait d'autant.

        Un journal **scellé** se refuse : il porte la référence d'un comptage
        avancé, et le desceller est un geste à part, qui demande son motif.
        """
        ctx = self.ctx
        ctx.guard(campaign, "count_journals")
        wanted = list(dict.fromkeys(journal_ids))
        if not wanted:
            return {"deleted": 0, "linesRemoved": 0}

        by_id = {j.id: j for j in ctx.journals.list(campaign.id)}
        unknown = [jid for jid in wanted if jid not in by_id]
        if unknown:
            raise NotFoundError(
                "Journal(aux) introuvable(s) dans cette campagne.",
                journalIds=unknown,
            )
        sealed = [str(by_id[jid].key) for jid in wanted if by_id[jid].is_sealed]
        if sealed:
            raise ConflictError(
                f"{len(sealed)} journal(aux) scellé(s) ne peuvent pas être "
                "supprimés : ils portent la référence d'un comptage avancé. "
                "Descellez-les d'abord depuis les comptages avancés.",
                locations=sealed,
            )

        lines_by_journal = ctx.journals.lines_by_journal(campaign.id)
        removed = [
            {
                "location": str(by_id[jid].key),
                "status": str(by_id[jid].status),
                "lines": len(lines_by_journal.get(jid, ())),
            }
            for jid in wanted
        ]
        lines = sum(entry["lines"] for entry in removed)
        with ctx.db.transaction() as conn:
            deleted = ctx.journals.reset_journals(
                campaign.id, wanted, actor=ctx.actor, conn=conn
            )
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.DELETE,
                entity_type="count_journal",
                summary=(
                    f"{deleted} journal(aux) de comptage vidé(s) et remis en "
                    f"attente, {lines} ligne(s) comptée(s) supprimée(s)."
                ),
                # Ce qui est parti, nommé : c'est le seul endroit où l'on pourra
                # encore lire quel emplacement, à quel statut, et combien de
                # lignes.
                before={"journals": removed},
                conn=conn,
            )
        ctx.forget_progress(campaign.id)
        return {"deleted": deleted, "linesRemoved": lines}

    # ------------------------------------------------------------- locations

    def set_location_status(
        self,
        campaign: Campaign,
        keys: Sequence[LocationKey],
        status: LocationStatus,
    ) -> dict[str, int]:
        """Activate or disable locations, keeping journals consistent.

        Disabling a location removes its journal: the specification requires a
        disabled location to leave the perimeter entirely — quantities, values
        and progress denominator alike. Re-activating recreates a pending one.

        **Un emplacement que seul un journal fait exister se désactive aussi.**
        Il n'est pas au référentiel — l'ERP n'y porte aucun stock — mais son
        comptage entre dans les écarts. Il y est inscrit au passage, pour que la
        décision se garde : son journal part avec elle, et sans cette ligne il
        ne resterait aucune trace de l'emplacement, ni moyen de le remettre.

        **En analyse, seul le retrait est ouvert.** C'est en lisant les écarts
        qu'on découvre un emplacement qui n'aurait pas dû être inventorié.
        Le remettre recréerait un journal vide que cette phase ne permet plus
        de remplir, et qui compterait comme un comptage manquant.
        """
        ctx = self.ctx
        ctx.guard(campaign, "location_scope")
        if (
            campaign.status is CampaignStatus.ANALYSIS
            and status is LocationStatus.ACTIVE
        ):
            raise ConflictError(
                "En phase d'analyse, un emplacement peut être retiré du "
                "périmètre mais pas y être remis : son journal serait recréé "
                "vide, et les journaux de comptage ne se chargent plus à ce "
                "stade.",
                status=str(campaign.status),
            )
        locations = ctx.referentials.locations_by_key(campaign.id)
        journals = {j.key: j for j in ctx.journals.list(campaign.id)}
        from_journals = journal_only_locations(journals.values(), locations)
        unknown = [
            str(k) for k in keys if k not in locations and k not in from_journals
        ]
        if unknown:
            raise NotFoundError(
                "Emplacement(s) inconnu(s) dans cette campagne.", locations=unknown
            )
        registered = [from_journals[k] for k in keys if k in from_journals]
        locations = {**locations, **{l.key: l for l in registered}}
        # Ce qui part avec les journaux, compté avant qu'ils ne partent : la
        # trace d'audit est le seul endroit où l'on pourra encore le lire.
        lines_removed: dict[str, int] = {}
        if status is LocationStatus.DISABLED:
            lines_by_journal = ctx.journals.lines_by_journal(campaign.id)
            lines_removed = {
                str(k): len(lines_by_journal.get(journals[k].id, ()))
                for k in keys
                if k in journals
            }

        with ctx.db.transaction() as conn:
            if registered:
                ctx.referentials.upsert_warehouses(
                    self._missing_warehouses(campaign, registered),
                    actor=ctx.actor, conn=conn,
                )
                ctx.referentials.upsert_locations(
                    registered, actor=ctx.actor, conn=conn
                )
            updated = ctx.referentials.set_location_status(
                campaign.id, keys, status, actor=ctx.actor, conn=conn
            )
            if status is LocationStatus.DISABLED:
                removed = ctx.journals.delete_journals_for_locations(
                    campaign.id, keys, conn=conn
                )
                created = 0
            else:
                removed = 0
                created = ctx.journals.ensure_journals(
                    campaign.id,
                    keys,
                    kinds={
                        k: _kind_for(locations[k]) for k in keys if k in locations
                    },
                    actor=ctx.actor,
                    conn=conn,
                )
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.STATUS_CHANGE,
                entity_type="location",
                summary=(
                    f"{updated} emplacement(s) → {status} "
                    f"({removed} journal(aux) supprimé(s), {created} créé(s))"
                ),
                after={
                    "status": str(status),
                    "locations": [str(k) for k in keys],
                    "registeredFromJournal": [str(l.key) for l in registered],
                    "countedLinesRemoved": lines_removed,
                },
                conn=conn,
            )
        return {"updated": updated, "journalsRemoved": removed, "journalsCreated": created}

    def _missing_warehouses(self, campaign: Campaign, locations: Sequence[Any]) -> list[Any]:
        """Les entrepôts que le référentiel ne connaît pas encore.

        Seulement ceux-là : réécrire un entrepôt existant remettrait son
        libellé et son type à ceux, par défaut, d'un emplacement né d'un
        journal.
        """
        from ..domain.models import Warehouse

        known = {w.warehouse_id for w in self.ctx.referentials.list_warehouses(campaign.id)}
        return [
            Warehouse(campaign_id=campaign.id, warehouse_id=wh, type=kind)
            for wh, kind in {
                l.warehouse_id: l.type for l in locations
                if l.warehouse_id not in known
            }.items()
        ]


def _kind_for(location: Any) -> Any:
    from ..domain.enums import JournalKind, LocationType

    return JournalKind.INVE if location.type is LocationType.LABEL else JournalKind.INVV
