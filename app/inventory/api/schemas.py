"""Request and response payloads for the HTTP API.

Separate from the domain models on purpose: the wire format is allowed to change
(camelCase for JavaScript, flattened shapes, extra display fields) without
touching the business objects, and a client can never inject a field the domain
did not intend to expose.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..domain.enums import (
    CampaignStatus,
    CountLineKind,
    CountSection,
    ExclusionScope,
    ItemType,
    JournalStatus,
    LocationStatus,
)
from ..services.campaign_service import MAX_BULK_DELETE
from ..services.zone_service import MAX_BULK_ZONES

__all__ = [
    "ApiModel",
    "ErrorPayload",
    "CreateCampaignRequest",
    "CloneCampaignRequest",
    "DeleteCampaignsRequest",
    "TransitionRequest",
    "ThresholdPayload",
    "UpdateThresholdsRequest",
    "CampaignConfigPayload",
    "ItemPatch",
    "ItemExclusionsRequest",
    "BomLinkPatch",
    "BomLinkKey",
    "BomActivationRequest",
    "TableExportRequest",
    "ImportRequest",
    "PasteRequest",
    "RowsRequest",
    "LocationStatusRequest",
    "JournalStatusRequest",
    "JournalLineRequest",
    "JournalScopeRequest",
    "UnsealRequest",
    "ZoneRequest",
    "ZoneBulkRequest",
    "ZoneBlankRowsRequest",
    "ZoneRenameRequest",
    "ZonePassesRequest",
    "ZoneNegativeRequest",
    "ZoneSectionLabelsRequest",
    "ZoneAssignmentRequest",
    "ManagerRow",
    "ManagerRowsRequest",
    "WarehouseAssignment",
    "WarehouseAssignmentRequest",
    "ZoneClosureRequest",
    "SheetLinesRequest",
    "ZoneDeleteRequest",
    "SheetLineDeleteRequest",
    "ArbitrationDecisionRequest",
    "BulkArbitrationDecision",
    "BulkArbitrationRequest",
    "ReclassifyRequest",
    "AnalysisRequest",
    "AdjustmentRowRequest",
]


class ApiModel(BaseModel):
    """Base for every payload: strict, and tolerant of camelCase input."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        populate_by_name=True,
    )


class ErrorPayload(ApiModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Campaign
# --------------------------------------------------------------------------- #

class CampaignConfigPayload(ApiModel):
    generic_warehouse: str = Field(default="B06VRAC", alias="genericWarehouse")
    generic_location: str = Field(default="GENERIQUE", alias="genericLocation")
    #: Deux au maximum : au-delà, la campagne annonçait un comptage que rien
    #: ne savait produire. Voir ``CampaignConfig.generic_passes``.
    generic_passes: int = Field(default=2, ge=1, le=2, alias="genericPasses")
    arbitration_tolerance: Decimal = Field(
        default=Decimal("0"), ge=0, le=1, alias="arbitrationTolerance"
    )
    max_bom_depth: int = Field(default=10, ge=1, le=25, alias="maxBomDepth")
    currency: str = "EUR"


class ThresholdPayload(ApiModel):
    item_type: ItemType = Field(alias="itemType")
    value_abs_eur: Decimal = Field(default=Decimal("1000"), ge=0, alias="valueAbsEur")
    qty_relative: Decimal | None = Field(default=None, ge=0, alias="qtyRelative")


class ItemPatch(ApiModel):
    """One article, edited in place.

    Every field is optional and ``None`` means "leave it alone": the grid sends
    what the user changed, not a whole row rebuilt from what happened to be on
    screen. The business key is not here — an article number is the identity of
    the line, and renaming it would be a different article.
    """

    name: str | None = None
    item_type: ItemType | None = Field(default=None, alias="itemType")
    category: str | None = None
    program: str | None = None
    unit: str | None = None
    std_price: Decimal | None = Field(default=None, ge=0, alias="stdPrice")
    #: Typed rather than free strings: an unknown scope has to be refused at the
    #: door, because stored it would only fail later, when the referential is
    #: read back and every screen breaks at once.
    exclusions: list[ExclusionScope] | None = None


class ItemExclusionsRequest(ApiModel):
    """The exclusion of a whole selection, in one decision.

    Setting it article by article is what people actually do — a family, a
    programme, a supplier's whole range — so the batch is the operation, not a
    convenience wrapper around the single edit. An empty ``exclusions`` puts the
    selection back fully in scope, which is the same gesture in reverse and must
    cost exactly as little.
    """

    item_numbers: list[str] = Field(min_length=1, max_length=50_000, alias="itemNumbers")
    exclusions: list[ExclusionScope] = Field(default_factory=list)


class BomLinkPatch(ApiModel):
    """One bill-of-materials edge, edited in place.

    Parent and child identify the edge, so they are required and never changed;
    changing either is deleting one link and creating another, which the grid
    already offers.
    """

    parent_item: str = Field(alias="parentItem", min_length=1)
    child_item: str = Field(alias="childItem", min_length=1)
    qty_per: Decimal | None = Field(default=None, gt=0, alias="qtyPer")
    unit: str | None = None
    #: Whether this version is in force. Only those are exploded.
    active: bool | None = None


class BomLinkKey(ApiModel):
    parent_item: str = Field(alias="parentItem", min_length=1)
    child_item: str = Field(alias="childItem", min_length=1)


class BomActivationRequest(ApiModel):
    """Put a batch of edges in force, or retire them."""

    links: list[BomLinkKey] = Field(min_length=1, max_length=50_000)
    active: bool


class TableColumn(ApiModel):
    key: str = Field(min_length=1)
    label: str = ""


class TableExportRequest(ApiModel):
    """A grid's visible rows, on their way to a spreadsheet.

    The rows come *from the client* rather than being recomputed server-side,
    and that is the point: what gets exported is what is on screen — the
    filtering, the sorting and the selection the user actually made. Rebuilding
    it from the query parameters would work for the two or three grids backed by
    a single endpoint and quietly lie for all the others.
    """

    title: str = Field(default="Export", max_length=120)
    columns: list[TableColumn] = Field(min_length=1, max_length=80)
    rows: list[dict[str, Any]] = Field(max_length=50_000)


class CreateCampaignRequest(ApiModel):
    code: str = Field(min_length=3, max_length=50)
    label: str = Field(default="", max_length=200)
    count_date: dt.date = Field(alias="countDate")
    config: CampaignConfigPayload | None = None
    thresholds: list[ThresholdPayload] | None = None


class CloneCampaignRequest(ApiModel):
    source_campaign_id: str = Field(alias="sourceCampaignId")
    code: str = Field(min_length=3, max_length=50)
    label: str = Field(default="", max_length=200)
    count_date: dt.date = Field(alias="countDate")
    include_zones: bool = Field(default=True, alias="includeZones")
    include_sheet_lines: bool = Field(default=True, alias="includeSheetLines")


class DeleteCampaignsRequest(ApiModel):
    """Le lot à retirer.

    Borné par le contrat lui-même et non seulement par le service : une liste
    sans borne est une requête qu'on peut envoyer, et refuser cent mille
    identifiants après les avoir lus coûte déjà de les avoir lus.
    """

    ids: list[str] = Field(min_length=1, max_length=MAX_BULK_DELETE)


class TransitionRequest(ApiModel):
    target: CampaignStatus


class UpdateThresholdsRequest(ApiModel):
    thresholds: list[ThresholdPayload]


class CampaignSettingsRequest(ApiModel):
    """Les réglages de campagne autres que les seuils.

    Un seul aujourd'hui. Une requête dédiée plutôt qu'un champ ajouté à la
    configuration complète : celle-ci porte l'emplacement générique, le nombre
    de comptages et la devise, qui sont gelés bien plus tôt, et les faire
    voyager ensemble obligerait l'écran à renvoyer des valeurs qu'il n'a pas le
    droit de changer.
    """

    allow_formulas: bool = Field(alias="allowFormulas")


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

class ImportRequest(ApiModel):
    """Options accompanying a multipart file upload."""

    sheet: str | None = None
    replace: bool = False
    dry_run: bool = Field(default=False, alias="dryRun")


class PasteRequest(ApiModel):
    """A clipboard block pasted into a grid."""

    text: str = Field(min_length=1)
    dry_run: bool = Field(default=False, alias="dryRun")
    replace: bool = False
    #: Autoriser l'écriture d'un ensemble amputé.
    #:
    #: Les grilles qui **remplacent** ce qui existe — le stock ERP, l'écart
    #: backflush, une nomenclature en mode remplacement — refusent d'écrire dès
    #: qu'une ligne est rejetée : les lignes manquantes deviendraient des lignes
    #: supprimées, et rien ne dirait lesquelles. Ce drapeau lève le refus, se
    #: voit dans le rapport du lot, et n'est jamais le défaut.
    allow_partial: bool = Field(default=False, alias="allowPartial")


class RowsRequest(ApiModel):
    """Rows typed or edited directly in a grid."""

    rows: list[dict[str, Any]]
    dry_run: bool = Field(default=False, alias="dryRun")
    replace: bool = False
    #: Autoriser l'écriture d'un ensemble amputé.
    #:
    #: Les grilles qui **remplacent** ce qui existe — le stock ERP, l'écart
    #: backflush, une nomenclature en mode remplacement — refusent d'écrire dès
    #: qu'une ligne est rejetée : les lignes manquantes deviendraient des lignes
    #: supprimées, et rien ne dirait lesquelles. Ce drapeau lève le refus, se
    #: voit dans le rapport du lot, et n'est jamais le défaut.
    allow_partial: bool = Field(default=False, alias="allowPartial")


class StockFlowRunRequest(ApiModel):
    """Which earlier campaign to compare against.

    The period is not part of the request: it *is* the two count dates. Letting
    it be typed would allow a period that does not match the inventories it
    claims to bracket.
    """

    baseline_campaign_id: str = Field(alias="baselineCampaignId", min_length=1)


# --------------------------------------------------------------------------- #
# Counting
# --------------------------------------------------------------------------- #

class LocationKeyPayload(ApiModel):
    warehouse_id: str = Field(alias="warehouseId")
    location_id: str = Field(default="", alias="locationId")


class LocationStatusRequest(ApiModel):
    locations: list[LocationKeyPayload] = Field(min_length=1)
    status: LocationStatus


class JournalStatusRequest(ApiModel):
    journal_ids: list[str] = Field(min_length=1, alias="journalIds")
    status: JournalStatus


class SnapshotCreateRequest(ApiModel):
    """Le libellé d'un point de restauration posé à la main."""

    label: str = Field(default="", max_length=200)


class JournalDeleteRequest(ApiModel):
    """Les journaux de comptage à supprimer, avec leurs lignes."""

    journal_ids: list[str] = Field(min_length=1, alias="journalIds")


class JournalScopeRequest(ApiModel):
    """Les emplacements qu'un journal ERP couvre réellement.

    Ils ne se déduisent pas de ses lignes : certaines ne portent un autre
    emplacement que pour matérialiser un déplacement. D'où une déclaration, et
    non un calcul.
    """

    locations: list[LocationKeyPayload] = Field(min_length=1)


class UnsealRequest(ApiModel):
    """Le descellement annule une preuve datée : il se motive."""

    reason: str = Field(min_length=1)


class JournalLineRequest(ApiModel):
    line_id: str | None = Field(default=None, alias="lineId")
    item_number: str = Field(min_length=1, alias="itemNumber")
    qty: Decimal | None = None
    unit: str = "PCE"
    comment: str = ""
    expected_version: int | None = Field(default=None, alias="expectedVersion")


# --------------------------------------------------------------------------- #
# GENERIQUE
# --------------------------------------------------------------------------- #

class ZoneRequest(ApiModel):
    code: str = Field(min_length=1, max_length=100)
    label: str = Field(default="", max_length=200)
    sector: str = Field(default="", max_length=120)
    display_order: int = Field(default=0, alias="displayOrder")
    passes: int | None = Field(default=None, ge=1, le=2)
    #: A zone created here carries no pre-printed article list, which is what a
    #: free-entry sheet *is*. Overridable for the caller who intends to load one
    #: right after.
    free_entry: bool = Field(default=True, alias="freeEntry")
    manager_code: str = Field(default="", alias="managerCode")
    #: Combien de lignes vierges chaque section imprime, par code de section.
    #:
    #: Ne concerne que la feuille vierge. Une section absente — ou à zéro — ne
    #: s'imprime pas : c'est ce qui permet à une zone de ne sortir que le bord
    #: de ligne, ou au contraire de sortir ses deux sections d'en-cours.
    #:
    #: Les bornes sont celles du domaine, qui refuse plutôt que de rogner :
    #: « 500 » tapé pour « 50 » coûte une rame avant que quiconque ne le voie.
    blank_rows: dict[str, int] | None = Field(default=None, alias="blankRows")


class ZoneBulkRequest(ApiModel):
    """Un lot de zones, tel qu'un bloc collé le décrit.

    L'écran analyse le collage — c'est lui qui connaît le vocabulaire des
    en-têtes — et envoie des zones déjà nommées. Le serveur les valide toutes
    avant d'en écrire une seule : trente zones créées et un refus sur la
    trente et unième laisserait un état que personne n'a voulu.
    """

    zones: list[ZoneRequest] = Field(min_length=1, max_length=MAX_BULK_ZONES)


class ZoneBlankRowsRequest(ApiModel):
    """Les lignes vierges d'une zone, section par section.

    Le dictionnaire est posé **en entier** : une section absente vaut zéro, et
    c'est bien ainsi qu'on retire une section de la page.
    """

    blank_rows: dict[str, int] = Field(default_factory=dict, alias="blankRows")


class ZoneRenameRequest(ApiModel):
    """Le nouveau nom d'une zone.

    Le libellé et le secteur sont facultatifs et ``None`` les laisse en place :
    renommer une zone est un geste sur son code, et l'écran qui ne propose que
    lui ne doit pas effacer les deux autres en passant.
    """

    code: str = Field(min_length=1, max_length=100)
    label: str | None = Field(default=None, max_length=200)
    sector: str | None = Field(default=None, max_length=120)


class ZonePassesRequest(ApiModel):
    """Bulk change of how many independent counts a selection of zones needs."""

    zone_ids: list[str] = Field(min_length=1, alias="zoneIds")
    passes: int = Field(ge=1, le=2)


class ZoneSectionLabelsRequest(ApiModel):
    """Les en-têtes de section imprimés en tête de feuille, pour une zone.

    Un code absent — ou dont le texte est vide — reprend le texte par défaut.
    C'est ce qui permet d'en personnaliser un sans recopier les deux autres, et
    d'annuler une personnalisation en vidant le champ.
    """

    labels: dict[CountSection, str] = Field(default_factory=dict)


class ZoneNegativeRequest(ApiModel):
    """Allow — or forbid again — negative counted quantities on a selection."""

    zone_ids: list[str] = Field(min_length=1, alias="zoneIds")
    allowed: bool


class ZoneAssignmentRequest(ApiModel):
    """Attach zones to a manager; an empty code detaches them."""

    zone_ids: list[str] = Field(min_length=1, alias="zoneIds")
    manager_code: str = Field(default="", alias="managerCode")


class ManagerRow(ApiModel):
    code: str = Field(min_length=1, max_length=60)
    label: str = Field(default="", max_length=120)
    #: Identity forwarded by the authentication proxy — usually an e-mail.
    actor: str = Field(default="", max_length=200)
    active: bool = True
    display_order: int = Field(default=0, alias="displayOrder")


class ManagerRowsRequest(ApiModel):
    managers: list[ManagerRow] = Field(min_length=1)


class WarehouseAssignment(ApiModel):
    warehouse_id: str = Field(min_length=1, max_length=60, alias="warehouseId")
    #: Empty clears the assignment and lets the ``AUTRES`` catch-all apply.
    manager_code: str = Field(default="", alias="managerCode")


class WarehouseAssignmentRequest(ApiModel):
    assignments: list[WarehouseAssignment] = Field(min_length=1)


class ZoneClosureRequest(ApiModel):
    """Déclarer une zone terminée, ou la rouvrir. La seule décision d'état
    qui reste au parcours de comptage."""

    closed: bool = True


class SheetLineRow(ApiModel):
    """Une ligne de feuille, telle qu'un écran la renvoie.

    **Un champ absent veut dire « je ne parle pas de ce champ ».** Ce n'est pas
    une commodité : c'est ce qui permet à deux écrans d'écrire la même feuille
    sans se marcher dessus. La fenêtre de saisie montre les quantités et les
    commentaires, donc elle en parle ; l'aperçu de mise en page montre le
    document — l'ordre des lignes, les intertitres, les sections — et n'en parle
    pas. Réordonner une feuille ne doit pas décider de ce qui a été compté
    dedans.

    **Un champ présent et vide veut dire « efface ».** L'autre moitié de la
    règle, et elle compte autant : sans elle, une case qu'on vide dans la
    fenêtre de saisie se remplirait de nouveau au rechargement.

    Le routeur transmet donc la charge utile telle qu'elle est arrivée
    (``model_dump(exclude_unset=True)``) et non complétée par les valeurs par
    défaut. Ces valeurs par défaut restent celles que l'absence produit côté
    service, pour tout champ dont l'absence n'a pas de sens propre : elles
    documentent le contrat sans le contredire.
    """

    id: str | None = None
    item_number: str = Field(alias="itemNumber")
    section: CountSection = CountSection.LINE_SIDE
    #: Article, intertitre ou ligne vide.
    #:
    #: Le défaut est l'article : tout ce qui écrivait des lignes avant que la
    #: mise en page existe continue de le faire sans rien dire de plus.
    line_kind: CountLineKind = Field(
        default=CountLineKind.ARTICLE, alias="lineKind"
    )
    #: Le texte d'un intertitre. Ignoré sur toute autre ligne.
    label: str = ""
    #: La désignation que la feuille impose, sur les seules feuilles B06VRAC.
    #:
    #: ``None`` — le champ absent — veut dire « je ne parle pas de la
    #: désignation, laisse-la ». C'est ce qui protège l'aperçu de mise en page :
    #: il renvoie l'ordre des lignes et les intertitres, jamais les noms, et
    #: réordonner une feuille ne doit pas décider de la façon dont elle nomme
    #: ses articles. Une chaîne vide, elle, **retire** l'écrasement.
    name: str | None = None
    #: Un nombre, ou l'opération que le compteur a écrite (« 3*48+7 »).
    #:
    #: Le type accepte le texte pour que l'expression **arrive jusqu'au
    #: service**, seul endroit qui connaisse la campagne et donc le réglage
    #: « Accepter des formules dans les comptages ». Déclarée ``Decimal`` seule,
    #: la validation Pydantic refusait l'opération ici, avec un message de
    #: contrat — « input should be a valid decimal » — qui ne dit rien à qui
    #: recopie une feuille et ne mentionne aucun réglage.
    #:
    #: La conversion reste obligatoire, elle a seulement lieu un cran plus loin :
    #: voir :func:`inventory.domain.formula.resolve_quantity`.
    #:
    #: **Le champ absent laisse la quantité en place** ; ``None`` et la chaîne
    #: vide, eux, l'effacent. Les deux se distinguent parce que les deux
    #: existent : l'aperçu de mise en page ne parle pas de comptage, la fenêtre
    #: de saisie si — et une case qu'on y vide doit se vider en base.
    qty: Decimal | str | None = None
    unit: str = "PCE"
    #: **Le champ absent laisse le commentaire en place**, comme la quantité, et
    #: pour la même raison : le commentaire est saisi dans la fenêtre de saisie,
    #: à côté de la quantité qu'il explique. Une chaîne vide l'efface.
    comment: str | None = None
    display_order: int | None = Field(default=None, alias="displayOrder")


class SheetLinesRequest(ApiModel):
    lines: list[SheetLineRow]
    replace: bool = False
    #: La version de la feuille que l'écran avait sous les yeux.
    #:
    #: Facultative parce que tous les appelants ne l'ont pas — un collage depuis
    #: Excel n'ajoute que des lignes, une extraction IA écrit une feuille qu'elle
    #: vient de lire. L'écran de saisie, lui, la transmet toujours : c'est là que
    #: deux personnes se retrouvent sur la même feuille.
    expected_version: int | None = Field(default=None, alias="expectedVersion")


class SheetLineDeleteRequest(ApiModel):
    """A selection of counting-sheet lines to remove."""

    line_ids: list[str] = Field(min_length=1, max_length=20_000, alias="lineIds")


class ZoneDeleteRequest(ApiModel):
    """Les zones à retirer, avec leurs feuilles — une ou tout un lot."""

    zone_ids: list[str] = Field(min_length=1, max_length=5_000, alias="zoneIds")


class BulkArbitrationDecision(ApiModel):
    """Une ligne d'arbitrage et la quantité que l'écran affiche pour elle."""

    id: str
    qty: Decimal


class BulkArbitrationRequest(ApiModel):
    """Valider d'un geste les quantités visibles à l'écran.

    Le corps portait auparavant une *règle* — « le n°1 partout », « le n°2
    partout », « les propositions » — et le serveur allait rechercher la
    quantité lui-même. C'est ce qui cassait : une quantité tapée dans le champ,
    ou posée là par un bouton de pré-remplissage local, n'existait pas côté
    serveur, si bien que « Valider tout » comptait comme non tranchées des
    lignes qui portaient un chiffre sous les yeux de l'utilisateur.

    Le choix de la règle reste ce qu'il a toujours été — un geste de
    remplissage — mais il se fait maintenant là où il se voit, dans les champs,
    et c'est leur contenu qui remonte.
    """

    decisions: list[BulkArbitrationDecision] = Field(default_factory=list)


class ArbitrationDecisionRequest(ApiModel):
    qty: Decimal = Field(ge=0)
    comment: str = ""


class ReclassifyRequest(ApiModel):
    """Move counting-sheet lines to another section.

    Used to resolve a WIP assembly that has no bill of materials: it is counted
    as itself instead of being exploded.
    """

    line_ids: list[str] = Field(min_length=1, alias="lineIds")
    section: CountSection = CountSection.WIP_OK


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

class CauseSharePayload(ApiModel):
    """Une des causes d'un écart : laquelle, ce qu'on en dit, et sa part."""

    cause_code: str = Field(alias="causeCode", min_length=1, max_length=12)
    comment: str = Field(default="", max_length=2000)
    #: En pour cent. Absente quand la part n'a pas été chiffrée.
    share_pct: Decimal | None = Field(default=None, alias="sharePct", gt=0, le=100)


class AnalysisRequest(ApiModel):
    item_number: str = Field(alias="itemNumber")
    cause_code: str | None = Field(default=None, alias="causeCode")
    comment: str = ""
    accepted: bool = False
    #: Jusqu'à trois causes. Quand la liste est donnée, elle décide — vide,
    #: elle veut dire « plus aucune cause ». Absente, ``causeCode`` et
    #: ``comment`` valent pour une cause unique, comme avant.
    causes: list[CauseSharePayload] | None = Field(default=None, max_length=3)


class CauseCreateRequest(ApiModel):
    """Une cause à ajouter au référentiel."""

    code: str = Field(min_length=1, max_length=12)
    label: str = Field(min_length=1, max_length=120)
    family: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=500)
    display_order: int | None = Field(default=None, alias="displayOrder", ge=0, le=9999)


class CauseUpdateRequest(ApiModel):
    """Ce qui change sur une cause. Ce qui est absent ne change pas."""

    label: str | None = Field(default=None, min_length=1, max_length=120)
    family: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    display_order: int | None = Field(default=None, alias="displayOrder", ge=0, le=9999)
    active: bool | None = None


class BulkAnalysisRequest(ApiModel):
    """Une cause posée sur un lot de lignes d'écart.

    Le commentaire vide ne vide rien : le formulaire du lot s'ouvre à blanc — il
    ne peut pas montrer vingt commentaires différents — donc son champ vide veut
    dire « je n'en parle pas ». Voir :meth:`CauseService.save_many`.
    """

    item_numbers: list[str] = Field(alias="itemNumbers", min_length=1, max_length=2000)
    cause_code: str | None = Field(default=None, alias="causeCode")
    comment: str = ""
    #: Jusqu'à trois causes, posées sur chaque ligne du lot. Mêmes règles que
    #: pour une ligne — voir :class:`AnalysisRequest`.
    causes: list[CauseSharePayload] | None = Field(default=None, max_length=3)


class AdjustmentRowRequest(ApiModel):
    id: str | None = None
    item_number: str = Field(alias="itemNumber")
    warehouse_id: str = Field(default="", alias="warehouseId")
    location_id: str = Field(default="", alias="locationId")
    kind: Literal["COUNT", "ADJUSTMENT", "RECOUNT", "OTHER"] = "ADJUSTMENT"
    qty: Decimal = Decimal("0")
    unit: str = "PCE"
    value: Decimal = Decimal("0")
    journal_number: str = Field(default="", alias="journalNumber")
    physical_date: dt.date | None = Field(default=None, alias="physicalDate")
    reason_code: str = Field(default="", alias="reasonCode")
    comment: str = ""
