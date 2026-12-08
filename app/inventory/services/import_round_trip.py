"""L'aller et le retour doivent coïncider.

L'application calcule une quantité — la consolidation GENERIQUE, une correction
saisie —, l'exploitant la porte dans l'ERP, et l'extraction suivante la
rapporte. Si ce qui revient n'est pas ce qui est parti, quelque chose s'est
passé en chemin, et ce quelque chose mérite d'être lu le jour même.

Ce qui l'a fait écrire
----------------------
Une campagne terrain. La consolidation avait produit 1 336,92 kg de résine ;
l'ERP l'a acceptée telle quelle — sa colonne « Compté » porte bien 1 336,92.
Mais entre l'extraction et l'import, une analyse rapide sous Power Query avait
typé la colonne en entier : 1 337 est revenu. Soixante-quatre quantités pesées
ou mesurées ont été arrondies de la même façon, et l'import les a acceptées
sans un mot. L'écart ne s'est vu que des jours plus tard.

Rien dans la chaîne ne pouvait le dire — sauf l'application, qui tenait les
deux chiffres et ne les a jamais comparés.

Ce que le contrôle ne fait pas
------------------------------
Il ne suppose **rien de la cause**. Arrondi en amont, séparateur décimal perdu,
collage partiel, ligne oubliée, correction faite dans l'ERP et pas ici : les
causes ne se connaissent qu'après, et une règle qui n'en couvrirait qu'une
laisserait passer les autres. Il constate que les deux chiffres diffèrent et
les nomme.

Il ne **corrige rien** non plus. La valeur de l'application prime et reste en
place ; c'est à l'exploitant de décider si c'est le retour ou l'aller qui a
tort. Écraser l'une par l'autre déciderait à sa place, et se tromperait la
moitié du temps.

Sauf pour la consolidation GENERIQUE
------------------------------------
Là, la décision a été prise, et dans l'autre sens : **ce qui revient de l'ERP
prime sur ce que la consolidation avait calculé**. Le journal a été posté
là-bas, corrigé là-bas s'il le fallait, et c'est lui qui ajuste le stock. Les
lignes de consolidation cèdent donc la place à l'import — voir
``JournalRepository.replace_imported_lines``.

Le constat reste fait, parce qu'il reste utile : savoir que 64 quantités sont
revenues arrondies se lit le jour même ou jamais. Seule sa conclusion change —
« la quantité importée s'applique » — et un second constat nomme ce qui a
disparu : un article que la consolidation comptait et que le fichier ne
rapporte pas n'est plus compté.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from decimal import Decimal

from ..domain.enums import DataSource
from ..domain.models import CountJournalLine
from ..ingest import RowError

__all__ = [
    "ROUND_TRIP_REPORTED",
    "consolidation_findings",
    "held_values",
    "round_trip_findings",
]

Held = dict[tuple[str, str], Decimal]

#: Combien de divergences sont **nommées** dans le rapport d'un lot.
#:
#: Le rapport part en JSONB dans ``import_batch`` et se relit à chaque
#: affichage. Quand le fichier tout entier a dérivé — une colonne retypée en
#: amont, un séparateur décimal perdu — ce sont des centaines de lignes qui
#: divergent, et les lire une à une n'apprend rien de plus que les vingt
#: premières.
#:
#: Le **compte**, lui, n'est jamais tronqué : c'est lui qui distingue la poignée
#: d'accidents de la dérive générale, et c'est la première chose à savoir.
ROUND_TRIP_REPORTED = 20


def round_trip_findings(
    held: Mapping[tuple[str, str], Decimal],
    lines: Sequence[CountJournalLine],
    *,
    reported: int = ROUND_TRIP_REPORTED,
) -> tuple[list[RowError], int]:
    """Ce que l'application tenait, comparé à ce que l'export rapporte.

    :param held: quantité calculée par l'application, par (journal, article).
        Seules les lignes qui en portent une sont comparables : ailleurs, l'ERP
        est la seule source et il n'y a pas d'aller à opposer au retour.
    :param lines: les lignes que l'import s'apprête à écrire.
    :returns: les constats à afficher, et leur **nombre total** — qui n'est pas
        la longueur de la liste dès que celle-ci est tronquée.
    """
    divergences = [
        (line, held[(line.journal_id, line.item_number)])
        for line in lines
        if (line.journal_id, line.item_number) in held
        and held[(line.journal_id, line.item_number)] != line.qty_imported
    ]
    findings = [
        RowError(
            # Zéro, et pas un numéro de ligne : ce constat porte sur la
            # campagne, pas sur une ligne du fichier. L'écran sait ne pas
            # afficher « Ligne 0 », qui enverrait chercher ce qui n'existe pas.
            0, "counted_quantity", line.qty_imported,
            f"{line.item_number} : l'application tient {calculee}, l'export en "
            f"rapporte {line.qty_imported}. La valeur de l'application est "
            "conservée — vérifiez ce qui a changé en chemin.",
        )
        for line, calculee in divergences[:reported]
    ]
    return findings, len(divergences)


def _plain(qty: Decimal | None) -> str:
    """Une quantité telle qu'on la lit : « 12 », pas « 12.000000 » ni « 1E+2 »."""
    return "" if qty is None else f"{qty.normalize():f}"


def held_values(
    lines_by_journal: Mapping[str, Sequence[CountJournalLine]],
    *,
    enforced: Collection[str],
) -> tuple[Held, Held]:
    """Ce que l'application tient avant un rechargement, en deux lots.

    :returns: ``(conservées, consolidées)`` par (journal, article).

        * *conservées* — les valeurs qu'un import ne remplace pas : une
          correction saisie. C'est le terme de comparaison de
          :func:`round_trip_findings`.
        * *consolidées* — celles que la consolidation GENERIQUE a écrites, et
          qui cèdent devant l'import : voir :func:`consolidation_findings`.

    Les lignes qu'un **forçage au stock ERP** a écrites ne sont dans aucun des
    deux : ce n'est pas un chiffre que l'application a calculé, c'est celui de
    l'ERP recopié faute de comptage.
    """
    kept: Held = {}
    consolidated: Held = {}
    for journal_id, group in lines_by_journal.items():
        for line in group:
            if line.qty_manual is None:
                continue
            if journal_id in enforced and line.source is DataSource.SYSTEM:
                continue
            target = (
                consolidated if line.source is DataSource.CONSOLIDATION else kept
            )
            target[(journal_id, line.item_number)] = line.qty_manual
    return kept, consolidated


def consolidation_findings(
    consolidated: Mapping[tuple[str, str], Decimal],
    lines: Sequence[CountJournalLine],
    *,
    reported: int = ROUND_TRIP_REPORTED,
) -> tuple[list[RowError], dict[str, int]]:
    """Ce que l'import remplace dans un journal rempli par la consolidation.

    Ne regarde que les journaux que le fichier **touche** : une consolidation
    dont le journal n'est pas dans l'export reste ce qu'elle est.

    :returns: les constats, et trois comptes — ``replaced`` (articles dont la
        quantité importée remplace celle de la consolidation), ``changed``
        (parmi eux, ceux dont le chiffre diffère) et ``dropped`` (articles que
        la consolidation comptait et que le fichier ne rapporte pas).
    """
    touched = {line.journal_id for line in lines}
    imported = {(line.journal_id, line.item_number): line for line in lines}
    replaced = [key for key in consolidated if key in imported]
    changed = [
        key for key in replaced if consolidated[key] != imported[key].qty_imported
    ]
    dropped = sorted(
        key for key in consolidated
        if key[0] in touched and key not in imported
    )
    counts = {
        "replaced": len(replaced), "changed": len(changed), "dropped": len(dropped),
    }
    if not replaced and not dropped:
        return [], counts

    findings = [
        RowError(
            0, "counted_quantity", len(replaced),
            f"Le journal avait été rempli par la consolidation : les quantités "
            f"importées priment et la remplacent pour {len(replaced)} article(s), "
            f"dont {len(changed)} avec un chiffre différent.",
        )
    ]
    findings.extend(
        RowError(
            0, "counted_quantity", imported[key].qty_imported,
            f"{key[1]} : la consolidation donnait {_plain(consolidated[key])}, "
            f"l'export en rapporte {_plain(imported[key].qty_imported)}. La "
            "quantité importée s'applique.",
        )
        for key in changed[:reported]
    )
    if dropped:
        named = ", ".join(key[1] for key in dropped[:reported])
        more = len(dropped) - reported
        findings.append(
            RowError(
                0, "item_number", len(dropped),
                f"{len(dropped)} article(s) comptés par la consolidation sont "
                f"absents du fichier et ne sont plus comptés dans ce journal : "
                f"{named}{f' et {more} autre(s)' if more > 0 else ''}. "
                "« Consolider et alimenter le journal » les y remet.",
            )
        )
    return findings, counts
