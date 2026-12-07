"""Un emplacement que la campagne ne connaît que par son journal de comptage.

Le référentiel des emplacements naît du stock ERP : un emplacement y entre parce
que l'ERP y porte du stock. Un journal de comptage, lui, peut arriver sur un
emplacement où l'ERP ne porte rien — un emplacement technique, une zone de
transit, une saisie au mauvais endroit. L'import lui crée un journal, ses
quantités entrent dans les écarts, et le référentiel n'en sait rien.

Ce qui en découlait : cet emplacement ne figurait dans aucune liste, donc ne
pouvait pas être désactivé — l'application le refusait comme « inconnu dans
cette campagne » — alors que son comptage pesait dans tous les totaux. Le seul
emplacement qu'on ne pouvait pas sortir du périmètre était justement celui qui
avait le moins de raisons d'y être.

La règle posée ici : **un journal suffit à faire exister un emplacement**. La
liste le montre, et le désactiver l'inscrit au référentiel — où la décision se
garde, puisque le journal, lui, part avec elle.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from .enums import DataSource, JournalKind, LocationStatus, LocationType
from .models import CountJournal, Location, LocationKey

__all__ = ["journal_only_locations", "location_from_journal"]


def location_from_journal(journal: CountJournal) -> Location:
    """L'emplacement qu'un journal de comptage fait exister.

    Le type se déduit de la nature du journal, à l'inverse de ce que fait la
    création d'un journal à partir d'un emplacement : un journal par étiquettes
    porte sur un emplacement à étiquettes, les autres sur du vrac.

    Actif, parce que c'est ce qu'il est tant que personne n'en a décidé
    autrement : son comptage entre dans les écarts.
    """
    return Location(
        campaign_id=journal.campaign_id,
        warehouse_id=journal.warehouse_id,
        location_id=journal.location_id,
        type=(
            LocationType.LABEL if journal.kind is JournalKind.INVE
            else LocationType.BULK
        ),
        status=LocationStatus.ACTIVE,
        source=DataSource.ERP_IMPORT,
    )


def journal_only_locations(
    journals: Iterable[CountJournal], known: Mapping[LocationKey, Location]
) -> dict[LocationKey, Location]:
    """Les emplacements que seuls des journaux font exister, par clé."""
    return {
        journal.key: location_from_journal(journal)
        for journal in journals
        if journal.key not in known
    }
