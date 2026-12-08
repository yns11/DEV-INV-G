"""La décision humaine sur un écart : sa cause, et ce qu'on en dit.

Un écart chiffré ne vaut que par ce qu'on en conclut. « −412 pièces » est une
mesure ; « −412 pièces, transfert non saisi entre deux bacs » est une décision,
et c'est elle qui alimente le plan d'action de la campagne suivante. Les deux
vivent dans `variance_analysis`, dans des colonnes séparées de la proposition
que le modèle a pu faire — une suggestion n'est jamais écrite à la place d'une
décision.

Pourquoi un module à part
-------------------------
La cause se pose depuis **deux** écrans maintenant : la vue Écarts, où l'on
traite ligne à ligne en regardant les chiffres, et la vue Causes, où l'on solde
ce qui reste. Le geste est le même ; seul l'endroit d'où on le fait change. Le
loger dans le service d'analyse le mettait au milieu du calcul des écarts, avec
lequel il n'a rien en commun sinon la table qu'il lit.

Un lot, et pourquoi il n'est pas N appels
-----------------------------------------
« Vingt lignes, même cause » est le geste réel de la fin d'analyse. Vingt appels
donneraient vingt transactions, vingt lignes d'audit et un échec possible au
douzième — la moitié du lot posée, l'autre non, et rien pour dire où ça s'est
arrêté. Ici : une transaction, une ligne d'audit qui nomme le lot.

Plusieurs causes par écart
--------------------------
Un écart en porte jusqu'à trois, chacune avec son commentaire et, si on sait la
chiffrer, sa part — voir :mod:`inventory.domain.causes`. La cause et le
commentaire de ``variance_analysis`` restent, comme reflet de la première : la
clôture, les exports et la publication lisent toujours la même chose.

Le référentiel des causes
-------------------------
Il était figé à ses quatorze lignes d'origine. Il s'allonge maintenant depuis
l'application, **à toute phase** : ajouter une cause ne change aucun chiffre, et
c'est en analysant — voire après la clôture, en préparant la campagne suivante —
qu'on s'aperçoit qu'il en manque une. Seul le droit d'écrire sur la campagne est
demandé, jamais une phase.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..db import new_id
from ..domain.causes import validate_causes
from ..domain.enums import AuditAction
from ..domain.models import AssignableCause, Campaign, CauseShare, VarianceAnalysis
from ..errors import ConflictError, NotFoundError, ValidationError
from .context import ServiceContext

#: Ce à quoi ressemble le code d'une cause : court, sans espace, lisible dans
#: une étiquette de grille (« cause 14 ») comme dans un export.
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,11}$")

__all__ = ["CauseService"]


class CauseService:
    """Poser une cause et un commentaire sur un écart, ou sur un lot."""

    def __init__(self, ctx: ServiceContext) -> None:
        self.ctx = ctx

    def causes(self, *, include_inactive: bool = False) -> list[AssignableCause]:
        """Le référentiel des causes, commun à toutes les campagnes.

        Sans les causes désactivées par défaut : c'est la liste qu'on propose
        pour en affecter une. L'écran de paramétrage, lui, les veut toutes.
        """
        return self.ctx.analysis.list_causes(active_only=not include_inactive)

    # ------------------------------------------------------------ référentiel

    def create_cause(
        self,
        campaign: Campaign,
        *,
        code: str,
        label: str,
        family: str = "",
        description: str = "",
        display_order: int | None = None,
    ) -> AssignableCause:
        """Ajouter une cause au référentiel.

        **Aucune garde de phase**, et c'est voulu — voir l'en-tête du module.
        Le droit d'écrire sur la campagne d'où l'on agit suffit.

        Le code est libre mais définitif : c'est par lui que les écarts
        désignent leur cause. Un code déjà pris est refusé plutôt que réutilisé,
        sans quoi créer « 14 » une seconde fois renommerait la première sous les
        écarts qui la citent.
        """
        ctx = self.ctx
        ctx.require_write(campaign)
        code = (code or "").strip()
        label = (label or "").strip()
        if not _CODE.match(code):
            raise ValidationError(
                "Le code d'une cause fait 1 à 12 caractères : lettres, chiffres, "
                "point, tiret ou souligné, sans espace.",
                code=code,
            )
        if not label:
            raise ValidationError("Le libellé de la cause est obligatoire.")
        existing = ctx.analysis.list_causes(active_only=False)
        if any(c.code.lower() == code.lower() for c in existing):
            raise ConflictError(
                f"La cause « {code} » existe déjà. Choisissez un autre code, ou "
                "modifiez la cause existante.",
                code=code,
            )
        cause = AssignableCause(
            code=code,
            label=label,
            family=(family or "").strip(),
            description=(description or "").strip(),
            display_order=(
                display_order if display_order is not None
                else _next_order(code, existing)
            ),
        )
        with ctx.db.transaction() as conn:
            if not ctx.analysis.create_cause(cause, actor=ctx.actor, conn=conn):
                raise ConflictError(  # pragma: no cover - course entre deux écritures
                    f"La cause « {code} » vient d'être créée par quelqu'un d'autre.",
                    code=code,
                )
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.CREATE,
                entity_type="assignable_cause",
                entity_id=code,
                summary=f"Cause ajoutée au référentiel : {code} — {label}",
                after=cause.model_dump(mode="json"),
                conn=conn,
            )
        return cause

    def update_cause(
        self,
        campaign: Campaign,
        code: str,
        *,
        label: str | None = None,
        family: str | None = None,
        description: str | None = None,
        display_order: int | None = None,
        active: bool | None = None,
    ) -> AssignableCause:
        """Corriger une cause, ou la retirer de la liste proposée.

        Seul ce qui est donné change. **Désactiver** une cause ne la retire
        d'aucun écart : elle cesse seulement d'être proposée. La supprimer
        n'existe pas — des écarts, parfois d'une campagne clôturée, la citent.
        """
        ctx = self.ctx
        ctx.require_write(campaign)
        previous = ctx.analysis.get_cause(code)
        if previous is None:
            raise NotFoundError("Cause introuvable dans le référentiel.", code=code)
        changed = previous.model_copy(update={
            key: value.strip() if isinstance(value, str) else value
            for key, value in {
                "label": label, "family": family, "description": description,
                "display_order": display_order, "active": active,
            }.items()
            if value is not None
        })
        if not changed.label:
            raise ValidationError("Le libellé de la cause est obligatoire.")
        with ctx.db.transaction() as conn:
            ctx.analysis.update_cause(changed, actor=ctx.actor, conn=conn)
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.UPDATE,
                entity_type="assignable_cause",
                entity_id=code,
                summary=(
                    f"Cause {code} désactivée" if previous.active and not changed.active
                    else f"Cause {code} réactivée" if changed.active and not previous.active
                    else f"Cause {code} modifiée : {changed.label}"
                ),
                before=previous.model_dump(mode="json"),
                after=changed.model_dump(mode="json"),
                conn=conn,
            )
        return changed

    # ------------------------------------------------------------- affectation

    def save(
        self,
        campaign: Campaign,
        *,
        item_number: str,
        cause_code: str | None = None,
        comment: str = "",
        accepted: bool = False,
        causes: Sequence[CauseShare] | None = None,
    ) -> VarianceAnalysis:
        """Une ligne, telle que le formulaire la montre.

        Ce qui est écrit est exactement ce qui est à l'écran, commentaire vidé
        compris : le champ était pré-rempli avec la valeur courante, donc
        l'effacer est un geste et non un oubli.

        Les colonnes de la proposition IA sont recopiées telles quelles. Les
        écraser ferait disparaître ce que le modèle avait dit au moment où
        quelqu'un a tranché — c'est-à-dire la seule trace permettant, plus tard,
        de savoir si la décision suivait la proposition ou s'en écartait.
        """
        ctx = self.ctx
        ctx.guard(campaign, "analysis")
        wanted = self._wanted(cause_code, comment, causes)
        self._check(wanted)
        previous = self._existing(campaign).get(item_number)
        analysis = self._build(
            campaign, item_number, wanted, comment, accepted, previous
        )
        with ctx.db.transaction() as conn:
            ctx.analysis.upsert_analysis(analysis, actor=ctx.actor, conn=conn)
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.UPDATE,
                entity_type="variance_analysis",
                entity_id=analysis.id,
                summary=f"{item_number} : cause {_codes(wanted)}",
                before=previous.model_dump(mode="json") if previous else None,
                after=analysis.model_dump(mode="json"),
                conn=conn,
            )
        return analysis

    def save_many(
        self,
        campaign: Campaign,
        *,
        item_numbers: Sequence[str],
        cause_code: str | None = None,
        comment: str = "",
        causes: Sequence[CauseShare] | None = None,
    ) -> int:
        """La même cause sur un lot de lignes, en une fois.

        **Un commentaire vide ne vide rien.** Le formulaire du lot s'ouvre à
        blanc — il ne peut pas montrer vingt commentaires différents — donc son
        champ vide veut dire « je n'en parle pas », et non « efface-les ». La
        règle est l'inverse de celle de :meth:`save`, et c'est la forme du
        formulaire qui la dicte : là, le champ montre ce qu'il va remplacer ;
        ici, il ne montre rien.

        Les lignes déjà porteuses de la cause demandée sont réécrites comme les
        autres plutôt que sautées : leur `updated_at` et leur analyste changent,
        ce qui est exact — quelqu'un vient bien de confirmer ce choix-là.
        """
        ctx = self.ctx
        ctx.guard(campaign, "analysis")
        wanted = list(dict.fromkeys(n for n in item_numbers if n))
        if not wanted:
            return 0
        shares = self._wanted(cause_code, comment, causes)
        self._check(shares)

        existing = self._existing(campaign)
        with ctx.db.transaction() as conn:
            for item_number in wanted:
                previous = existing.get(item_number)
                analysis = self._build(
                    campaign,
                    item_number,
                    _keeping_comments(shares, previous),
                    comment or (previous.comment if previous else ""),
                    bool(shares),
                    previous,
                )
                ctx.analysis.upsert_analysis(analysis, actor=ctx.actor, conn=conn)
            ctx.record(
                campaign_id=campaign.id,
                action=AuditAction.UPDATE,
                entity_type="variance_analysis",
                summary=(
                    f"{len(wanted)} écart(s) : cause {_codes(shares)} "
                    "affectée en lot"
                ),
                conn=conn,
            )
        return len(wanted)

    # -- interne ------------------------------------------------------------

    def _existing(self, campaign: Campaign) -> dict[str, VarianceAnalysis]:
        return {
            a.item_number: a for a in self.ctx.analysis.list_analyses(campaign.id)
        }

    @staticmethod
    def _wanted(
        cause_code: str | None,
        comment: str,
        causes: Sequence[CauseShare] | None,
    ) -> list[CauseShare]:
        """Les causes demandées, quelle que soit la forme de la demande.

        Deux formes arrivent ici : la liste — jusqu'à trois causes — et
        l'ancienne, une cause et un commentaire, que la vue Causes et
        l'acceptation d'une proposition du modèle emploient encore. La liste,
        quand elle est donnée, décide : une liste **vide** veut dire « plus
        aucune cause », pas « reprends l'ancienne forme ».
        """
        if causes is not None:
            return [c for c in causes if c.cause_code]
        if cause_code:
            return [CauseShare(cause_code=cause_code, comment=comment)]
        return []

    def _check(self, causes: Sequence[CauseShare]) -> None:
        """Refuser, en nommant tout ce qui ne va pas, des causes incohérentes."""
        known = {c.code for c in self.ctx.analysis.list_causes(active_only=False)}
        problems = validate_causes(causes, known=known)
        if problems:
            raise ValidationError(" ".join(problems), problems=problems)

    def _build(
        self,
        campaign: Campaign,
        item_number: str,
        causes: Sequence[CauseShare],
        comment: str,
        accepted: bool,
        previous: VarianceAnalysis | None,
    ) -> VarianceAnalysis:
        return VarianceAnalysis(
            id=previous.id if previous else new_id(),
            campaign_id=campaign.id,
            item_number=item_number,
            # Sans cause, le commentaire reste celui de l'écart : on peut noter
            # ce qu'on a constaté avant de savoir à quoi l'attribuer. Avec, il
            # se déduit de la première — voir `VarianceAnalysis`.
            causes=list(causes),
            comment=comment,
            analyst=self.ctx.actor,
            accepted=accepted,
            ai_suggested_cause=previous.ai_suggested_cause if previous else None,
            ai_confidence=previous.ai_confidence if previous else None,
            ai_rationale=previous.ai_rationale if previous else "",
        )


def _codes(causes: Sequence[CauseShare]) -> str:
    """Les codes retenus, pour une ligne d'audit : « 3 », « 3 + 7 », ou « — »."""
    return " + ".join(c.cause_code for c in causes) or "—"


def _keeping_comments(
    causes: Sequence[CauseShare], previous: VarianceAnalysis | None
) -> list[CauseShare]:
    """Les causes d'un lot, avec les commentaires que le lot ne remplace pas.

    Le formulaire du lot s'ouvre à blanc : un commentaire laissé vide y veut
    dire « je n'en parle pas ». Pour la première cause, le commentaire de
    l'écart est donc gardé, comme avant. Pour les suivantes, il ne l'est que si
    la cause est **la même** au même rang — recopier sur une cause le
    commentaire écrit pour une autre lui ferait dire ce qu'elle n'a pas dit.
    """
    if previous is None:
        return list(causes)
    out: list[CauseShare] = []
    for index, cause in enumerate(causes):
        kept = cause.comment
        if not kept:
            if index == 0:
                kept = previous.comment
            elif (
                index < len(previous.causes)
                and previous.causes[index].cause_code == cause.cause_code
            ):
                kept = previous.causes[index].comment
        out.append(cause.model_copy(update={"comment": kept}))
    return out


def _next_order(code: str, existing: Sequence[AssignableCause]) -> int:
    """Le rang d'une cause nouvelle dans la liste.

    Un code numérique se range à sa valeur — « 14 » vient après « 13 » et avant
    « 99 », qui doit rester en fin de liste : c'est « Autre / à qualifier ».
    Un code qui n'en est pas un va juste avant ce dernier recours.
    """
    if code.isdigit():
        return int(code)
    below_fallback = [c.display_order for c in existing if c.display_order < 99]
    return max(below_fallback, default=0) + 1
