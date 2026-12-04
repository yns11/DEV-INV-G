"""What a counting sheet may be printed as, and when.

A counting sheet is three different documents depending on what is already
known, and offering the wrong one produces paper nobody can use:

* **sans références** — a blank grid. Only meaningful for a free-entry zone,
  where nothing is known in advance. Offering it for a zone whose article list
  *is* known would throw that list away and ask the counter to rewrite it.
* **sans quantités** — the article list, quantities left empty. This is the
  sheet handed to a counter. It exists as soon as the sheet **carries** article
  lines — whatever the zone was declared as.
* **avec quantités** — the record of what came back. It cannot exist before the
  count has started, because there is nothing to record.

The rules live here, in the pure layer, so the API, the screen and the tests all
read the same matrix instead of each re-deriving it.

**Ce qui décide de la liste, c'est la feuille, pas le drapeau.** Le drapeau
« saisie libre » dit comment la zone a été créée ; il ne dit pas si quelqu'un lui
a, depuis, posé une liste — l'éditeur de mise en page, la saisie ligne à ligne ou
la copie d'une campagne en posent sans y toucher. Une zone ainsi déclarée mais
qui porte quinze articles se voyait refuser l'impression de sa liste au motif
qu'elle « n'a aucune liste d'articles à imprimer » : un refus faux, affiché sous
les quinze lignes qu'il prétendait absentes.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import Any

from .enums import CampaignStatus, CountLineKind

__all__ = [
    "PrintMode",
    "BLANK_ROWS_PER_SECTION",
    "MAX_BLANK_ROWS_PER_SECTION",
    "available_print_modes",
    "counter_mode",
    "has_article_lines",
    "print_refusal",
]


class PrintMode(StrEnum):
    """The three documents a sheet can be printed as."""

    #: No pre-printed article at all — a grid of empty rows to be filled by hand.
    BLANK = "blank"
    #: The article list, with the quantity column left empty.
    LIST = "list"
    #: The article list with the counted quantities — the record.
    FILLED = "filled"
    #: Impression groupée seulement : **chaque zone dans sa feuille à compter**
    #: — sa liste sans quantités si elle en a une, sinon sa grille vierge.
    #: Ce n'est pas un quatrième document, c'est le choix « tout imprimer » :
    #: la pile remise aux compteurs la veille de l'inventaire mélange les deux,
    #: et l'obtenir en deux impressions puis la réinterclasser à la main par
    #: zone est exactement le travail que l'outil doit éviter. Il se résout zone
    #: par zone par :func:`counter_mode` et n'atteint jamais le rendu.
    COUNTER = "counter"


#: Extra empty rows appended per section on a sheet handed to a counter, so an
#: article nobody listed can be written down instead of being remembered. Sized
#: from what actually turns up: the line side is where surprises happen, the two
#: WIP sections much less so.
#:
#: Revu à la baisse — 5 et 3 au départ — sur les feuilles réelles : les lignes
#: rendues ici sont des lignes qui restent sur la page, et une section qui se
#: termine sur trois cases vides pousse la suivante sur un second feuillet que
#: personne ne voulait imprimer.
BLANK_ROWS_PER_SECTION = {"LINE_SIDE": 4, "WIP": 2, "WIP_OK": 2}


#: Le plafond de lignes vierges qu'une section d'une zone en saisie libre peut
#: demander. Cent vingt lignes remplissent près de trois pages A4 pour une seule
#: section ; au-delà, ce qu'on imprime n'est plus une feuille de comptage.
#:
#: Zéro est une valeur pleine et entière, et c'est la raison d'être du réglage :
#: une section à zéro **ne s'imprime pas**. Beaucoup de zones n'ont ni WIP ni
#: WIP assemblé, et la feuille vierge sortait pourtant avec trois bandeaux.
MAX_BLANK_ROWS_PER_SECTION = 120


def has_article_lines(lines: Iterable[Any]) -> bool:
    """La feuille porte-t-elle au moins un article à faire compter ?

    Un intertitre et une ligne vide n'en sont pas : une feuille qui ne
    contiendrait qu'eux n'a pas de liste à imprimer.
    """
    return any(
        getattr(line, "line_kind", CountLineKind.ARTICLE) is CountLineKind.ARTICLE
        and getattr(line, "item_number", "")
        for line in lines
    )


def available_print_modes(
    *, free_entry: bool, has_list: bool, status: CampaignStatus
) -> tuple[PrintMode, ...]:
    """The modes offered for one zone, in the order they make sense.

    :param free_entry: the zone was declared as free entry — counted on a blank
        grid. It keeps that grid even once lines have been typed into it.
    :param has_list: the sheet carries article lines. This, and not
        *free_entry*, decides whether there is a list to print.
    :param status: the campaign's phase. Quantities only exist once counting has
        started, so the record is not offered before then.
    """
    modes: list[PrintMode] = []
    if has_list or not free_entry:
        modes.append(PrintMode.LIST)
    if free_entry:
        modes.append(PrintMode.BLANK)
    if status is not CampaignStatus.PREPARATION:
        modes.append(PrintMode.FILLED)
    return tuple(modes)


def counter_mode(*, free_entry: bool, has_list: bool) -> PrintMode | None:
    """La feuille à remettre au compteur pour cette zone.

    Sa liste sans quantités dès qu'elle en a une ; sa grille vierge si elle est
    en saisie libre et n'en a pas ; rien sinon — une zone déclarée avec liste
    qui n'en porte encore aucune n'a pas de feuille, et l'imprimer vierge
    ferait réécrire à la main une liste qui doit d'abord être chargée.
    """
    if has_list:
        return PrintMode.LIST
    if free_entry:
        return PrintMode.BLANK
    return None


def print_refusal(
    mode: PrintMode, *, free_entry: bool, has_list: bool, status: CampaignStatus
) -> str | None:
    """Why *mode* is refused for this zone, or ``None`` when it is allowed.

    The message is the one shown to the user, so it says what is missing rather
    than that something is forbidden.
    """
    if mode is PrintMode.COUNTER:
        if counter_mode(free_entry=free_entry, has_list=has_list) is not None:
            return None
        return (
            "Cette zone n'a encore aucune liste d'articles. Chargez-la, ou "
            "déclarez la zone en saisie libre pour l'imprimer vierge."
        )
    if mode in available_print_modes(
        free_entry=free_entry, has_list=has_list, status=status
    ):
        return None
    if mode is PrintMode.FILLED:
        return (
            "Aucune quantité n'a encore été comptée : le relevé rempli n'existe "
            "qu'à partir de la phase de comptage."
        )
    if mode is PrintMode.BLANK:
        return (
            "Cette zone a une liste d'articles pré-imprimée. Imprimez-la plutôt "
            "sans quantités : la feuille vierge la ferait réécrire à la main."
        )
    return (
        "Cette zone est en saisie libre : elle n'a aucune liste d'articles à "
        "imprimer. Choisissez la feuille vierge et son nombre de lignes."
    )
