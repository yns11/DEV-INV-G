"""Les causes d'un écart : combien, lesquelles, et ce que chacune pèse.

Un écart portait une cause. La réalité est rarement aussi nette : −412 pièces,
c'est souvent un transfert non saisi *et* un rebut non déclaré. Choisir l'une
des deux pour le rapport revient à taire l'autre, et celle qu'on tait est celle
que le plan d'action de la campagne suivante n'adressera pas.

Un écart en porte donc jusqu'à :data:`MAX_CAUSES`, chacune avec son commentaire
et, si on sait la chiffrer, sa part.

Deux règles vivent ici, dans la couche pure.

Ce qu'on accepte
----------------
:func:`validate_causes` — trois au plus, chaque cause connue du référentiel,
jamais la même deux fois, des parts strictement positives et dont la somme ne
dépasse pas cent.

La somme n'a **pas** à faire cent. Exiger le total obligerait à inventer un
chiffre pour la part qu'on n'a pas encore comprise, et un pourcentage inventé
est pire qu'un pourcentage absent : il se lit comme une mesure.

Ce que chaque cause pèse
------------------------
:func:`split` — la part de l'écart que la répartition par cause attribue à
chacune :

* une cause chiffrée pèse ce qu'elle annonce ;
* les causes non chiffrées se partagent **à parts égales** ce que les autres
  laissent ;
* si toutes sont chiffrées et que le total n'atteint pas cent, le reste n'est
  attribué à personne : c'est la part de l'écart qui n'est pas encore
  expliquée, et elle doit se voir comme telle.

Ainsi une cause seule, sans pourcentage, pèse tout l'écart — exactement ce
qu'elle pesait quand il n'y en avait qu'une.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from .models import AssignableCause, CauseShare, VarianceAnalysis, VarianceLine

__all__ = ["MAX_CAUSES", "summarise", "split", "split_by_cause", "validate_causes"]

#: Combien de causes un écart peut porter.
#:
#: Trois, et pas davantage : au-delà, la répartition ne dit plus « voici ce qui
#: s'est passé » mais « voici tout ce qui aurait pu se passer ».
MAX_CAUSES = 3

_HUNDRED = Decimal(100)
_ZERO = Decimal(0)


def validate_causes(
    causes: Sequence[CauseShare], *, known: Collection[str]
) -> list[str]:
    """Ce qui empêche d'enregistrer ces causes. Liste vide : rien.

    Des messages, et non une exception : l'écran les affiche tous d'un coup,
    plutôt que de faire corriger la première erreur pour découvrir la seconde.

    :param known: les codes que le référentiel connaît — actifs **ou non** :
        une cause désactivée ne se propose plus, mais un écart qui la porte déjà
        doit pouvoir être réenregistré sans qu'on l'oblige à en changer.
    """
    problems: list[str] = []
    if len(causes) > MAX_CAUSES:
        problems.append(
            f"Un écart porte au plus {MAX_CAUSES} causes ; {len(causes)} ont été "
            "données."
        )
    seen: set[str] = set()
    for index, cause in enumerate(causes, start=1):
        if not cause.cause_code:
            problems.append(f"Cause n°{index} : aucune cause n'est choisie.")
            continue
        if cause.cause_code not in known:
            problems.append(
                f"Cause n°{index} : « {cause.cause_code} » n'existe pas dans le "
                "référentiel des causes."
            )
        if cause.cause_code in seen:
            problems.append(
                f"Cause n°{index} : « {cause.cause_code} » est déjà retenue pour "
                "cet écart. Regroupez-les en une seule ligne."
            )
        seen.add(cause.cause_code)
        share = cause.share_pct
        if share is not None and not _ZERO < share <= _HUNDRED:
            problems.append(
                f"Cause n°{index} : la part doit être comprise entre 0 et 100 % "
                f"(reçu : {share})."
            )
    total = sum((c.share_pct for c in causes if c.share_pct is not None), _ZERO)
    if total > _HUNDRED:
        problems.append(
            f"Les parts totalisent {total.normalize():f} % : elles ne peuvent pas "
            "dépasser 100 %."
        )
    return problems


def split(causes: Sequence[CauseShare]) -> tuple[list[tuple[str, Decimal]], Decimal]:
    """La fraction de l'écart attribuée à chaque cause, et celle qui reste.

    :returns: ``([(code, fraction), …], reste)`` — les fractions sont entre 0
        et 1, et leur somme avec le reste vaut exactement 1. Sans cause, tout
        l'écart est le reste.
    """
    if not causes:
        return [], Decimal(1)
    given = sum((c.share_pct for c in causes if c.share_pct is not None), _ZERO)
    left = max(_ZERO, _HUNDRED - given)
    unspecified = [c for c in causes if c.share_pct is None]
    each = left / len(unspecified) if unspecified else _ZERO

    out = [
        (c.cause_code, (c.share_pct if c.share_pct is not None else each) / _HUNDRED)
        for c in causes
    ]
    remainder = _ZERO if unspecified else left / _HUNDRED
    return out, remainder


def summarise(causes: Sequence[CauseShare]) -> str:
    """Les causes d'un écart sur une ligne, pour un export.

    « 3 (60 %) : transfert non saisi ; 7 (40 %) : rebut du 12 ». Une colonne et
    non trois : un tableur ne sait pas qu'une ligne en a une et la suivante
    trois, et des colonnes vides deux fois sur trois se lisent comme des oublis.
    """
    parts = []
    for cause in causes:
        text = cause.cause_code
        if cause.share_pct is not None:
            text += f" ({cause.share_pct.normalize():f} %)"
        if cause.comment:
            text += f" : {cause.comment}"
        parts.append(text)
    return " ; ".join(parts)


def split_by_cause(
    lines: Iterable[VarianceLine],
    *,
    analyses: Mapping[str, VarianceAnalysis],
    causes: Mapping[str, AssignableCause],
) -> dict[str, Any]:
    """La valeur des écarts, répartie par cause retenue.

    Ce qui n'est attribué à aucune cause est rendu **explicitement**, et non
    tu : « combien ne comprend-on pas encore ? » est la question qui décide du
    plan d'action de la campagne suivante.

    Un écart qui porte plusieurs causes se répartit entre elles selon
    :func:`split`. L'attribuer en entier à la première aurait fait disparaître
    les autres de la seule vue qui sert à décider quoi corriger.

    ``items`` compte les écarts où la cause **figure**, pas des fractions
    d'écart : un écart partagé entre deux causes compte pour chacune.
    """
    buckets: dict[str, dict[str, Any]] = {}
    unassigned: dict[str, Any] = {
        "code": None, "label": "Non affecté", "value": 0.0, "absValue": 0.0,
        "items": 0,
    }
    for line in lines:
        if line.variance_value == 0:
            continue
        analysis = analyses.get(line.item_number)
        shares, remainder = split(analysis.causes if analysis else [])
        value = float(line.variance_value)
        for code, fraction in shares:
            known = causes.get(code)
            target = buckets.setdefault(code, {
                "code": code,
                "label": known.label if known else code,
                "family": known.family if known else "",
                "value": 0.0,
                "absValue": 0.0,
                "items": 0,
            })
            target["value"] += value * float(fraction)
            target["absValue"] += abs(value) * float(fraction)
            target["items"] += 1
        if remainder > 0:
            unassigned["value"] += value * float(remainder)
            unassigned["absValue"] += abs(value) * float(remainder)
            unassigned["items"] += 1

    rows = sorted(buckets.values(), key=lambda b: -b["absValue"])
    if unassigned["items"]:
        rows.append(unassigned)
    total_abs = sum(r["absValue"] for r in rows) or 1.0
    for row in rows:
        row["share"] = round(row["absValue"] / total_abs, 4)
    return {
        "rows": rows,
        "unassignedShare": round(unassigned["absValue"] / total_abs, 4),
    }
