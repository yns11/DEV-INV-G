"""Consolidation of the GENERIQUE location — replacement for ``Compil GENERIQUE.xlsx``.

GENERIQUE is a single ERP location that physically covers dozens of areas: line
sides, picking zones, quality/metrology/expertise rooms, laboratories. Each area
is counted twice on paper by two independent teams, arbitrated when the two
counts disagree, then the whole thing is aggregated into **one** INVV counting
journal for ``B06VRAC / GENERIQUE``.

The legacy chain was: 40 Excel tabs → a ``DATA`` tab → five Power Query steps
(``BDL``, ``MOMOK``, ``ECLATEE``, ``JOURNAL``) → a copy/paste into the ERP.

What this module changes
------------------------
=================================  ==========================================
Legacy behaviour                    Behaviour here
=================================  ==========================================
Blank cell == 0                     Blank means *not counted* and is reported
Inner join drops unknown parents    Unknown parents are reported as exceptions
Section read from a text cell       Section is typed data, aliased at import
Exclusions applied only at the end  Applied per scope (ALL / GENERIC / BOM)
No trace of the explosion           Full ``parent → child`` breakdown kept
Silent unit mismatch                Unit coherence is a control finding
=================================  ==========================================

The output is deterministic: same inputs → byte-identical journal, which is what
makes a campaign reproducible months later from its frozen dossier.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from .bom import BomCycleError, BomIndex, ExplosionResult
from .enums import (
    ControlSeverity,
    CountLineKind,
    CountSection,
    ItemType,
    SheetPass,
)
from .models import (
    ArbitrationLine,
    ConsolidatedLine,
    ControlFinding,
    CountSheet,
    CountSheetLine,
    Item,
    WipBreakdown,
    Zone,
)
from .quantities import ZERO, quantize_qty

__all__ = [
    "ZoneCounts",
    "ConsolidationInput",
    "ConsolidationResult",
    "ZonePassLine",
    "build_arbitration_lines",
    "resolve_zone_quantities",
    "zone_pass_lines",
    "consolidate_generic",
]


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #

@dataclass(slots=True)
class ZoneCounts:
    """Everything needed to resolve one zone's retained quantities."""

    zone: Zone
    sheets: Sequence[CountSheet]
    #: All lines of all sheets of this zone, keyed by ``sheet.id``.
    lines_by_sheet: Mapping[str, Sequence[CountSheetLine]]
    #: Arbitration decisions recorded for this zone.
    arbitrations: Sequence[ArbitrationLine] = ()

    @property
    def passes_required(self) -> int:
        """How many independent counts *this* zone expects.

        Carried by the zone, not by the campaign: a single-pass zone cannot
        produce an arbitration discrepancy, so it must not be told that one of
        its two counts is missing.
        """
        return self.zone.passes


@dataclass(slots=True)
class ConsolidationInput:
    """Full input of a consolidation run."""

    campaign_id: str
    zones: Sequence[ZoneCounts]
    items: Mapping[str, Item]
    bom: BomIndex
    #: Relative gap under which pass-2 is accepted without arbitration.
    arbitration_tolerance: Decimal = ZERO
    #: When False, zones that are not fully counted are skipped instead of
    #: contributing partial data. Used for the live "preview" during counting.
    require_done_zones: bool = True
    #: ERP stock of the GENERIQUE location, per article.
    #:
    #: Not used to compute anything counted — it is the list of what *should*
    #: have been found there. An article the ERP carries and nobody wrote on any
    #: sheet gets an explicit zero line, because in the ERP a missing line means
    #: "untouched" and only a zero means "looked for, not found".
    book_stock: Mapping[str, Decimal] = field(default_factory=dict)
    #: Resolve a pending arbitration instead of refusing to.
    #:
    #: The posted consolidation must never guess: a zone whose two counts
    #: disagree has no retained quantity until somebody arbitrates. But the
    #: variance shown *while* counting has to move at every entry, and refusing
    #: to answer would leave the screen frozen on the book stock until the last
    #: arbitration. So the live view takes the best provisional reading and says
    #: it is provisional; the posted run keeps blocking.
    provisional: bool = False


@dataclass(slots=True)
class ConsolidationResult:
    """Journal-ready output plus everything needed to explain it."""

    campaign_id: str
    lines: list[ConsolidatedLine] = field(default_factory=list)
    breakdown: list[WipBreakdown] = field(default_factory=list)
    findings: list[ControlFinding] = field(default_factory=list)
    #: Zones that contributed to this run.
    zones_included: list[str] = field(default_factory=list)
    #: Zones skipped because they are not finished.
    zones_skipped: list[str] = field(default_factory=list)

    @property
    def total_qty(self) -> Decimal:
        return quantize_qty(sum((line.qty for line in self.lines), ZERO))

    @property
    def blocking(self) -> list[ControlFinding]:
        return [f for f in self.findings if f.severity is ControlSeverity.BLOCKER]

# --------------------------------------------------------------------------- #
# Step 1 — reconcile the two passes
# --------------------------------------------------------------------------- #

def _index_lines(
    lines: Iterable[CountSheetLine],
) -> dict[tuple[str, CountSection], Decimal]:
    """Sum a sheet's lines per (item, section).

    A sheet may legitimately list the same article twice (two pallets, two
    sub-areas), so quantities are summed rather than de-duplicated.

    Une case laissée vide compte **zéro**. La feuille énumère ce qu'on s'attend
    à trouver dans la zone ; ne rien écrire en face d'une référence dit qu'il
    n'y en avait pas, et c'est un écart à expliquer. L'écarter du total la
    faisait disparaître du stock compté : l'article gardait son stock ERP en
    face de rien, sans jamais apparaître nulle part comme manquant.

    Les intertitres et les lignes vides, eux, ne sont pas des articles : ils ne
    portent aucune quantité, et leur référence vide en agrégerait une sous la
    clé ``("", …)``.
    """
    out: dict[tuple[str, CountSection], Decimal] = defaultdict(Decimal)
    for line in lines:
        if line.line_kind is not CountLineKind.ARTICLE or not line.item_number:
            continue
        out[(line.item_number, line.section)] += line.qty
    return {k: quantize_qty(v) for k, v in out.items()}


def _pass_totals(
    zone: ZoneCounts,
) -> tuple[
    dict[tuple[str, CountSection], Decimal],
    dict[tuple[str, CountSection], Decimal],
]:
    """Les deux passages d'une zone, chacun sommé par (article, section).

    Une seule lecture pour les trois usages — la comparaison à arbitrer, la
    quantité retenue, et le classeur de repli. Ils lisaient auparavant les
    feuilles chacun de leur côté, avec le même code recopié : une différence
    d'un caractère entre deux de ces copies aurait fait diverger l'écran de
    l'arbitrage et le chiffre posté, sans que rien ne le dise.

    Une clé absente d'un passage y est **absente**, pas nulle. C'est la
    distinction qui sépare « une seule équipe a compté cette référence » de
    « les deux ont compté, l'une a trouvé zéro » : la première est un
    avertissement, la seconde une divergence à arbitrer.
    """
    by_pass: dict[SheetPass, dict[tuple[str, CountSection], Decimal]] = {}
    for sheet in zone.sheets:
        totals = _index_lines(zone.lines_by_sheet.get(sheet.id, ()))
        existing = by_pass.setdefault(sheet.pass_no, {})
        for key, qty in totals.items():
            existing[key] = quantize_qty(existing.get(key, ZERO) + qty)
    return by_pass.get(SheetPass.PASS_1, {}), by_pass.get(SheetPass.PASS_2, {})


@dataclass(slots=True, frozen=True)
class ZonePassLine:
    """Une ligne de zone telle qu'on la relit : deux comptages et une décision.

    Ce qu'elle porte est ce dont on a besoin pour **refaire** le calcul, pas son
    résultat : la quantité retenue s'en déduit par les règles de
    :func:`resolve_zone_quantities`, et le classeur de repli la recalcule par
    formule plutôt que de la recopier.
    """

    item_number: str
    section: CountSection
    #: ``None`` quand le passage ne porte pas la référence — voir
    #: :func:`_pass_totals`.
    qty_pass_1: Decimal | None
    qty_pass_2: Decimal | None
    #: La quantité tranchée, et seulement si elle l'a été.
    qty_arbitrated: Decimal | None
    #: La désignation que la feuille impose, vide quand elle suit le référentiel.
    #:
    #: Portée jusqu'ici parce que le classeur de repli montre **le document**,
    #: pas le référentiel : la feuille de zone qu'il écrit doit nommer les
    #: articles comme le papier les nomme.
    designation: str = ""


def zone_pass_lines(zone: ZoneCounts) -> list[ZonePassLine]:
    """Ce qu'une zone porte, une ligne par (article, section).

    Ordonné par référence puis section, donc reproductible : deux exécutions
    sur les mêmes données donnent le même document.
    """
    p1, p2 = _pass_totals(zone)
    decisions = _resolved_decisions(zone)
    names = _sheet_designations(zone)
    keys = set(p1) | set(p2) | set(decisions)
    return [
        ZonePassLine(
            item_number=item_number,
            section=section,
            qty_pass_1=p1.get((item_number, section)),
            qty_pass_2=p2.get((item_number, section)),
            qty_arbitrated=decisions.get((item_number, section)),
            designation=names.get((item_number, section), ""),
        )
        for item_number, section in sorted(keys, key=lambda k: (k[0], str(k[1])))
    ]


def _sheet_designations(zone: ZoneCounts) -> dict[tuple[str, CountSection], str]:
    """Les désignations que les feuilles de la zone imposent.

    Le passage 1 tranche quand les deux en portent une : c'est lui qui porte le
    document, et le passage 2 en est la copie.
    """
    out: dict[tuple[str, CountSection], str] = {}
    for sheet in sorted(zone.sheets, key=lambda s: str(s.pass_no)):
        for line in zone.lines_by_sheet.get(sheet.id, ()):
            if line.name and (line.item_number, line.section) not in out:
                out[(line.item_number, line.section)] = line.name
    return out


def _resolved_decisions(
    zone: ZoneCounts,
) -> dict[tuple[str, CountSection], Decimal]:
    """Les arbitrages **tranchés**, et eux seuls.

    Une quantité préremplie en lot est une suggestion posée dans un champ ;
    la poster comme si quelqu'un l'avait choisie viderait de son sens le fait
    de demander.
    """
    return {
        (a.item_number, a.section): a.qty_arbitrated
        for a in zone.arbitrations
        if a.is_resolved and a.qty_arbitrated is not None
    }


def build_arbitration_lines(
    zone: ZoneCounts,
    *,
    campaign_id: str,
    id_factory,
) -> list[ArbitrationLine]:
    """Materialise the pass-1 / pass-2 comparison for a zone.

    Produces one line per (item, section) present in **either** pass, so that an
    article counted by one team and missed by the other shows up — the legacy
    process compared only what both sheets happened to contain.

    :param id_factory: callable returning a fresh identifier per line.
    """
    p1, p2 = _pass_totals(zone)
    existing_decisions = {
        (a.item_number, a.section): a for a in zone.arbitrations
    }

    out: list[ArbitrationLine] = []
    for key in sorted(set(p1) | set(p2), key=lambda k: (k[0], str(k[1]))):
        item_number, section = key
        prior = existing_decisions.get(key)
        # **Une référence absente d'un passage y vaut zéro, pas « inconnu ».**
        # Les deux passages portent le même document : si la ligne n'est pas sur
        # la feuille n°2, c'est que l'équipe n'y a rien inscrit — et une case
        # vide compte zéro partout ailleurs. Le tiret qui s'affichait à la place
        # n'était pas qu'un détail d'affichage : il laissait la ligne sans
        # quantité à reprendre, donc sans rien à valider, et l'arbitrage de la
        # zone restait ouvert sur une ligne que personne ne pouvait trancher.
        q1 = p1.get(key, ZERO)
        q2 = p2.get(key, ZERO)
        # **Une décision porte sur deux chiffres, et meurt avec eux.** Un
        # arbitrage dit « entre 12 et 15, je retiens 12 » ; si le comptage n°2
        # passe ensuite de 15 à 40, la phrase ne veut plus rien dire. Elle
        # restait pourtant, et la consolidation postait 12 contre un comptage
        # que plus personne n'avait regardé. La ligne redevient donc ouverte —
        # avec sa proposition, pour ne pas faire retaper le chiffre, mais sans
        # la signature qui la validait.
        moved = prior is not None and (
            prior.qty_pass_1 != q1 or prior.qty_pass_2 != q2
        )
        out.append(
            ArbitrationLine(
                id=prior.id if prior else id_factory(),
                campaign_id=campaign_id,
                zone_id=zone.zone.id,
                item_number=item_number,
                section=section,
                qty_pass_1=q1,
                qty_pass_2=q2,
                qty_arbitrated=prior.qty_arbitrated if prior else None,
                decided_by=None if moved else (prior.decided_by if prior else None),
                decided_at=None if moved else (prior.decided_at if prior else None),
                comment=(
                    "Un comptage a changé depuis l'arbitrage : à revoir."
                    if moved else (prior.comment if prior else "")
                ),
            )
        )
    return out


def resolve_zone_quantities(
    zone: ZoneCounts,
    *,
    passes_required: int | None = None,
    arbitration_tolerance: Decimal = ZERO,
    provisional: bool = False,
) -> tuple[dict[tuple[str, CountSection], Decimal], list[ControlFinding]]:
    """Retained quantity per (item, section) for one zone.

    Resolution order — the first rule that applies wins:

    1. an explicit arbitration decision (``qty_arbitrated``);
    2. the two passes agree (or differ within *arbitration_tolerance*) → pass 2,
       which is the later and better-informed count;
    3. only one pass exists (single-pass zone, or the zone was counted once)
       → that pass, flagged as a warning **only when two passes were expected**;
    4. otherwise → the zone is not resolvable and a BLOCKER is emitted.

    :param passes_required: overrides the zone's own :attr:`Zone.passes`. A zone
        configured for a single count is not missing anything, so it must not be
        told that "only one team counted" — that warning only means something
        when two were expected.
    """
    if passes_required is None:
        passes_required = zone.passes_required
    findings: list[ControlFinding] = []
    p1, p2 = _pass_totals(zone)
    decisions = _resolved_decisions(zone)

    retained: dict[tuple[str, CountSection], Decimal] = {}
    for key in set(p1) | set(p2) | set(decisions):
        item_number, section = key
        if key in decisions:
            retained[key] = decisions[key]
            continue

        q1, q2 = p1.get(key), p2.get(key)
        if q1 is not None and q2 is not None:
            if q1 == q2:
                retained[key] = q2
                continue
            base = max(abs(q1), abs(q2))
            if arbitration_tolerance > 0 and base > 0 and (
                abs(q2 - q1) / base <= arbitration_tolerance
            ):
                retained[key] = q2
                continue
            findings.append(
                ControlFinding(
                    code="ARBITRATION_PENDING",
                    severity=ControlSeverity.BLOCKER,
                    message=(
                        f"Zone {zone.zone.code} — {item_number} : comptage n°1 = {q1}, "
                        f"comptage n°2 = {q2}. Arbitrage requis."
                    ),
                    entity_type="zone",
                    entity_id=zone.zone.id,
                    item_number=item_number,
                    context={"pass1": str(q1), "pass2": str(q2),
                             "section": str(section)},
                )
            )
            if provisional:
                # Le comptage n°2 est le plus tardif, donc le mieux informé —
                # sauf quand il est à zéro : une case laissée vide et un « rien
                # trouvé » se ressemblent sur le papier, et retenir zéro ferait
                # apparaître un écart de tout le stock d'une référence sur la
                # foi d'un encodage peut-être inachevé. Dans ce cas le comptage
                # n°1 tient jusqu'à l'arbitrage.
                retained[key] = q1 if q2 == 0 else q2
            continue

        single = q2 if q2 is not None else q1
        if single is None:  # unreachable given the key set, kept for safety
            continue
        retained[key] = single
        if passes_required >= 2:
            findings.append(
                ControlFinding(
                    code="SINGLE_PASS_ONLY",
                    severity=ControlSeverity.WARNING,
                    message=(
                        f"Zone {zone.zone.code} — {item_number} n'a été compté que "
                        f"par une seule équipe ({'n°2' if q2 is not None else 'n°1'})."
                    ),
                    entity_type="zone",
                    entity_id=zone.zone.id,
                    item_number=item_number,
                    context={"section": str(section)},
                )
            )

    return retained, findings


# --------------------------------------------------------------------------- #
# Step 2 — consolidate every zone into one journal
# --------------------------------------------------------------------------- #

def consolidate_generic(payload: ConsolidationInput) -> ConsolidationResult:
    """Aggregate every GENERIQUE zone into an ERP-ready INVV journal.

    Per section:

    * ``LINE_SIDE`` — counted quantity credited to the article as-is;
    * ``WIP_OK``    — the assembly is declared in the ERP, credited as-is;
    * ``WIP``       — the assembly is not declared, so it is exploded through
      the bill of materials and its **components** are credited instead.

    Articles excluded from the GENERIQUE scope (or excluded entirely) are dropped
    *after* the explosion, so a WIP assembly that is itself out of scope still
    correctly credits its in-scope components.
    """
    result = ConsolidationResult(campaign_id=payload.campaign_id)
    items = payload.items

    line_side: dict[str, Decimal] = defaultdict(Decimal)
    wip_ok: dict[str, Decimal] = defaultdict(Decimal)
    wip_exploded: dict[str, Decimal] = defaultdict(Decimal)
    contributors: dict[str, set[str]] = defaultdict(set)

    # Ce que l'éclatement n'a pas su éclater, **avec sa quantité et ses zones** :
    # le constat ne bloque plus la consolidation, il doit donc dire à lui seul
    # ce qui reste hors du journal — un nom d'article sans chiffre renverrait
    # chercher la feuille pour savoir de combien on parle.
    unknown_parents: dict[str, Decimal] = defaultdict(Decimal)
    unknown_zones: dict[str, set[str]] = defaultdict(set)
    truncated_parents: set[str] = set()

    for zone_counts in payload.zones:
        zone = zone_counts.zone
        if payload.require_done_zones and not _zone_is_complete(zone_counts):
            result.zones_skipped.append(zone.code)
            continue
        result.zones_included.append(zone.code)

        retained, zone_findings = resolve_zone_quantities(
            zone_counts,
            arbitration_tolerance=payload.arbitration_tolerance,
            provisional=payload.provisional,
        )
        result.findings.extend(zone_findings)

        assemblies: dict[str, Decimal] = defaultdict(Decimal)
        for (item_number, section), qty in retained.items():
            if qty == 0:
                continue
            # Un produit fini n'entre dans GENERIQUE que par la porte du WIP,
            # d'où il ressort éclaté en composants. Compté en bord de ligne ou
            # en WIP assemblé, il compterait une deuxième fois ce que ses
            # composants comptent déjà — et il est bien plus cher qu'eux.
            if section is not CountSection.WIP and _is_finished(item_number, items):
                _report_finished_outside_wip(
                    item_number=item_number,
                    section=section,
                    qty=qty,
                    zone_counts=zone_counts,
                    findings=result.findings,
                )
                continue
            contributors[item_number].add(zone.code)
            if section is CountSection.LINE_SIDE:
                line_side[item_number] += qty
            elif section is CountSection.WIP_OK:
                wip_ok[item_number] += qty
                _warn_if_not_assembly(item_number, items, zone.code, result.findings)
            else:  # CountSection.WIP
                assemblies[item_number] += qty

        if assemblies:
            try:
                explosion = payload.bom.explode(assemblies, zone_code=zone.code)
            except BomCycleError as exc:
                result.findings.append(
                    ControlFinding(
                        code="BOM_CYCLE",
                        severity=ControlSeverity.BLOCKER,
                        message=(
                            f"Zone {zone.code} : {exc}. La nomenclature doit être "
                            "corrigée avant consolidation."
                        ),
                        entity_type="bom",
                        context={"cycle": exc.cycle},
                    )
                )
                continue
            _merge_explosion(
                explosion, wip_exploded, contributors, zone.code, result.breakdown
            )
            for parent in explosion.unknown_parents:
                unknown_parents[parent] += assemblies[parent]
                unknown_zones[parent].add(zone.code)
            truncated_parents |= explosion.truncated_parents

    _report_explosion_gaps(
        unknown_parents, unknown_zones, truncated_parents, result.findings
    )

    # ---- assemble the journal ------------------------------------------------
    all_items = set(line_side) | set(wip_ok) | set(wip_exploded)
    for item_number in sorted(all_items):
        item = items.get(item_number)
        if item is not None and item.excluded_from_generic:
            continue
        qty_ls = quantize_qty(line_side.get(item_number, ZERO))
        qty_ok = quantize_qty(wip_ok.get(item_number, ZERO))
        qty_wip = quantize_qty(wip_exploded.get(item_number, ZERO))
        total = quantize_qty(qty_ls + qty_ok + qty_wip)
        if total == 0:
            # A net-zero article still deserves a journal line only if it was
            # genuinely counted at zero; a zero produced by offsetting sections
            # is a data problem, so surface it rather than emit a silent line.
            if qty_ls or qty_ok or qty_wip:
                result.findings.append(
                    ControlFinding(
                        code="NET_ZERO_CONSOLIDATION",
                        severity=ControlSeverity.WARNING,
                        message=(
                            f"{item_number} : les sections se compensent exactement "
                            "(total consolidé nul). À vérifier."
                        ),
                        entity_type="consolidation",
                        item_number=item_number,
                        context={"lineSide": str(qty_ls), "wipOk": str(qty_ok),
                                 "wipExploded": str(qty_wip)},
                    )
                )
            continue

        if item is None:
            # **Hors référentiel, hors journal.** La ligne partait quand même,
            # et c'était la seule quantité du journal que rien ne pouvait
            # valoriser : ni désignation, ni prix, ni type, donc aucun écart
            # calculable et aucune règle de matérialité applicable. Postée dans
            # l'ERP, elle y désigne un article qui n'existe pas dans le
            # référentiel de la campagne — un import qui échoue à la ligne près,
            # ou pire, un article homonyme.
            #
            # La règle est la même que partout ailleurs : le référentiel fait
            # foi, et une référence inconnue est une erreur de ligne, jamais un
            # article créé par effet de bord. La quantité n'est pas perdue pour
            # autant — elle est nommée, chiffrée, rattachée à ses zones, et la
            # pastille « Hors référentiel » de l'écran la montre.
            result.findings.append(
                ControlFinding(
                    code="UNKNOWN_ITEM",
                    severity=ControlSeverity.WARNING,
                    message=(
                        f"{item_number} est compté dans GENERIQUE mais absent du "
                        "référentiel articles de la campagne : sa quantité est "
                        "écartée du journal consolidé. Ajoutez-le au référentiel, "
                        "ou corrigez la référence sur la feuille."
                    ),
                    entity_type="consolidation",
                    item_number=item_number,
                    context={
                        "qty": str(total),
                        "zone": ", ".join(sorted(contributors.get(item_number, ()))),
                        "lineSide": str(qty_ls),
                        "wipOk": str(qty_ok),
                        "wipExploded": str(qty_wip),
                    },
                )
            )
            continue

        result.lines.append(
            ConsolidatedLine(
                campaign_id=payload.campaign_id,
                item_number=item_number,
                qty=total,
                unit=item.unit if item else "PCE",
                qty_line_side=qty_ls,
                qty_wip_ok=qty_ok,
                qty_wip_exploded=qty_wip,
                zone_codes=sorted(contributors.get(item_number, ())),
            )
        )

    # Ce qui a réellement produit une ligne — pas ce qui a été touché. Un
    # article dont les sections se compensent n'a pas de ligne, et « compté à
    # zéro » est précisément le cas que la ligne explicite doit couvrir.
    _append_uncounted_zeros(
        payload, counted={line.item_number for line in result.lines}, result=result
    )

    result.breakdown.sort(
        key=lambda b: (b.zone_code, b.parent_item, b.child_item)
    )
    return result


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _zone_is_complete(zone: ZoneCounts) -> bool:
    """Une zone entre dans la consolidation une fois **déclarée terminée**.

    C'était auparavant lu dans le statut de chaque feuille, qu'il fallait faire
    avancer à la main quatre fois par feuille. La question posée était pourtant
    la même — « cette zone est-elle finie ? » — et elle a maintenant une réponse
    unique, portée par la zone : la date de clôture.
    """
    return zone.zone.closed_at is not None


def _is_finished(item_number: str, items: Mapping[str, Item]) -> bool:
    item = items.get(item_number)
    return item is not None and item.item_type is ItemType.FINISHED


def _sheets_carrying(
    zone_counts: ZoneCounts, item_number: str, section: CountSection
) -> list[str]:
    """Which of the zone's sheets carry this line, named as a human would.

    The finding has to be actionable: somebody is going to walk to a stack of
    paper and pull one sheet out of it. « Zone FI ASSY M3.1, comptage n°2 » is
    what lets them do that; an article number alone does not.
    """
    out: list[str] = []
    for sheet in zone_counts.sheets:
        lines = zone_counts.lines_by_sheet.get(sheet.id, ())
        if any(
            l.item_number == item_number and l.section is section
            for l in lines
        ):
            out.append(
                f"comptage n°{1 if sheet.pass_no is SheetPass.PASS_1 else 2}"
            )
    return out


def _report_finished_outside_wip(
    *,
    item_number: str,
    section: CountSection,
    qty: Decimal,
    zone_counts: ZoneCounts,
    findings: list[ControlFinding],
) -> None:
    """Say where a finished product was counted, and that it does not count.

    Two different situations, deliberately two codes. On the line side it is a
    mistake — a finished product has no business there, and the quantity is
    almost certainly a component's. In WIP assembled it is a legitimate note:
    the assembly exists and somebody wanted it on record, but its components are
    already counted through the explosion, so crediting it too would double them.
    """
    zone = zone_counts.zone
    sheets = _sheets_carrying(zone_counts, item_number, section)
    where = f"zone {zone.code}" + (f" ({', '.join(sheets)})" if sheets else "")
    if section is CountSection.LINE_SIDE:
        findings.append(
            ControlFinding(
                code="FINISHED_ON_LINE_SIDE",
                severity=ControlSeverity.WARNING,
                message=(
                    f"{item_number} est un produit fini compté en bord de ligne "
                    f"— {where}, quantité {qty}. Non retenu dans le stock : un "
                    "produit fini ne se compte qu'en WIP, pour être éclaté."
                ),
                entity_type="consolidation",
                entity_id=zone.id,
                item_number=item_number,
                context={"zone": zone.code, "sheets": ", ".join(sheets),
                         "qty": str(qty), "section": str(section)},
            )
        )
        return
    findings.append(
        ControlFinding(
            code="FINISHED_IN_WIP_OK",
            severity=ControlSeverity.INFO,
            message=(
                f"{item_number} est un produit fini compté en WIP assemblé "
                f"— {where}, quantité {qty}. Retenu à titre indicatif "
                "seulement : ses composants sont déjà comptés par l'éclatement."
            ),
            entity_type="consolidation",
            entity_id=zone.id,
            item_number=item_number,
            context={"zone": zone.code, "sheets": ", ".join(sheets),
                     "qty": str(qty), "section": str(section)},
        )
    )


def _append_uncounted_zeros(
    payload: ConsolidationInput, *, counted: set[str], result: ConsolidationResult
) -> None:
    """Close the journal with an explicit zero for what nobody found.

    In the ERP an absent line means "this article was not part of the count";
    only a line at zero means "we looked, and there was nothing". Everything the
    ERP carries in GENERIQUE and no sheet mentions therefore gets a zero, or the
    count would silently leave that stock standing.

    Finished products are left out: they are never counted in GENERIQUE as
    themselves — only exploded out of a WIP line — so a zero against one would
    assert something the count never measured.
    """
    items = payload.items
    extra: list[str] = []
    for item_number, book_qty in payload.book_stock.items():
        if book_qty == 0 or item_number in counted:
            continue
        item = items.get(item_number)
        if item is not None and (
            item.excluded_from_generic or item.item_type is ItemType.FINISHED
        ):
            continue
        extra.append(item_number)

    for item_number in sorted(extra):
        item = items.get(item_number)
        result.lines.append(
            ConsolidatedLine(
                campaign_id=payload.campaign_id,
                item_number=item_number,
                qty=ZERO,
                unit=item.unit if item else "PCE",
            )
        )
        # Un constat par article, et non un seul qui en compterait cinquante :
        # c'est la liste elle-même qu'on va relire, pour aller vérifier que ce
        # stock a bien disparu. Le regroupement les ramène à une ligne à
        # l'écran de toute façon.
        result.findings.append(
            ControlFinding(
                code="UNCOUNTED_WITH_BOOK_STOCK",
                severity=ControlSeverity.WARNING,
                message=(
                    f"{item_number} porte {payload.book_stock[item_number]} en stock "
                    "ERP GENERIQUE et n'a été compté nulle part : le journal le "
                    "solde explicitement à zéro."
                ),
                entity_type="consolidation",
                item_number=item_number,
                context={"bookQty": str(payload.book_stock[item_number])},
            )
        )


def _merge_explosion(
    explosion: ExplosionResult,
    target: dict[str, Decimal],
    contributors: dict[str, set[str]],
    zone_code: str,
    breakdown: list[WipBreakdown],
) -> None:
    for child, qty in explosion.components.items():
        target[child] = quantize_qty(target.get(child, ZERO) + qty)
        contributors[child].add(zone_code)
    breakdown.extend(explosion.breakdown)


def _warn_if_not_assembly(
    item_number: str,
    items: Mapping[str, Item],
    zone_code: str,
    findings: list[ControlFinding],
) -> None:
    """A ``WIP_OK`` line must reference a semi-finished or finished article."""
    item = items.get(item_number)
    if item is not None and not item.is_assembly:
        findings.append(
            ControlFinding(
                code="WIP_OK_NOT_ASSEMBLY",
                severity=ControlSeverity.WARNING,
                message=(
                    f"Zone {zone_code} — {item_number} est déclaré en section "
                    "« WIP assemblé » mais n'est ni un semi-fini ni un produit fini."
                ),
                entity_type="consolidation",
                item_number=item_number,
                context={"itemType": str(item.item_type)},
            )
        )


def _report_explosion_gaps(
    unknown_parents: Mapping[str, Decimal],
    unknown_zones: Mapping[str, set[str]],
    truncated_parents: set[str],
    findings: list[ControlFinding],
) -> None:
    """Ce que l'éclatement a laissé de côté, et pourquoi.

    **Un assemblage sans nomenclature ne bloque plus la consolidation.** Il la
    bloquait, pour ne pas reproduire la jointure interne du classeur, qui
    faisait disparaître la quantité sans un mot. Mais les nomenclatures sont
    gelées pendant le comptage : le jour J, quatre assemblages sans structure
    arrêtaient le journal de tout un emplacement, et la seule issue était de
    reclasser des lignes dont on n'avait pas décidé qu'elles devaient l'être.

    Ce qui était à éviter n'était pas l'absence de la quantité, c'était son
    **silence**. Le constat reste donc, en avertissement, et il porte tout ce
    qu'il faut pour en décider après coup : l'article, la quantité, les zones.
    La quantité n'entre pas dans le journal — elle n'a pas de composants à
    créditer, et la créditer à l'assemblage lui-même est une décision
    (« WIP assemblé ») que personne n'a prise.
    """
    for parent in sorted(unknown_parents):
        qty = quantize_qty(unknown_parents[parent])
        zones = ", ".join(sorted(unknown_zones.get(parent, ())))
        findings.append(
            ControlFinding(
                code="WIP_WITHOUT_BOM",
                severity=ControlSeverity.WARNING,
                message=(
                    f"{parent} est compté en WIP — quantité {qty}, {zones} — mais "
                    "n'a aucune nomenclature : il ne peut pas être éclaté et sa "
                    "quantité est écartée du journal consolidé. Reclassez la "
                    "ligne en « WIP assemblé » pour la compter telle quelle, ou "
                    "corrigez la nomenclature."
                ),
                entity_type="bom",
                item_number=parent,
                context={
                    "remedy": "reclassify_wip_ok",
                    "qty": str(qty),
                    "zone": zones,
                },
            )
        )
    for parent in sorted(truncated_parents):
        findings.append(
            ControlFinding(
                code="BOM_DEPTH_TRUNCATED",
                severity=ControlSeverity.WARNING,
                message=(
                    f"{parent} : l'éclatement a été arrêté à la profondeur maximale "
                    "configurée. Vérifier la structure fantôme."
                ),
                entity_type="bom",
                item_number=parent,
            )
        )
