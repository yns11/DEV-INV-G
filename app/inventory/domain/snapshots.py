"""Ce qu'un point de restauration garde, et quand il se prend.

Un point de restauration est l'état complet d'**une** campagne à un instant
donné : de quoi la ramener exactement là, quelle que soit la façon dont elle en
est sortie — un import, un collage, une saisie, un changement de phase.

Deux décisions vivent ici, dans la couche pure, parce que ce sont des règles et
non de la plomberie : *quelles tables* font l'état d'une campagne, et *quels
gestes* méritent qu'on en prenne un avant.

Quelles tables
--------------
:data:`SNAPSHOT_TABLES` les nomme une par une, dans l'ordre où elles se
réécrivent — une table après celles dont elle dépend. :data:`EXCLUDED_TABLES`
nomme celles qu'on laisse, avec la raison. Les deux listes ensemble doivent
couvrir **tout** le schéma : une table ajoutée demain et oubliée ici serait une
table qu'une restauration laisserait dans l'état d'après, à côté de toutes les
autres ramenées à l'état d'avant. Un contrôle compare donc ces listes au schéma
réel, et vérifie l'ordre contre les contraintes de la base.

Quels gestes
------------
Tout ce qui écrit sur une campagne passe par une route. Chacune relève d'une
:class:`CheckpointPolicy` :

* ``STEP`` — une étape : un chargement, une action en lot, un changement de
  phase. Un point est pris **avant, à chaque fois**.
* ``EDIT`` — une retouche : une ligne corrigée, une feuille saisie. Un point au
  plus toutes les :data:`EDIT_INTERVAL`, sans quoi une journée de saisie
  remplirait la liste de points qui ne diffèrent que d'une case, et chasserait
  ceux qui comptent.
* ``NONE`` — rien de ce que la route écrit n'entre dans l'état gardé.

Une route que personne n'a classée est une **étape**. C'est le défaut prudent :
mieux vaut un point de trop qu'un geste qu'on ne peut pas défaire, et un
contrôle exige de toute façon qu'elle soit classée.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "CAMPAIGN_ROW_COLUMNS",
    "EDIT_INTERVAL",
    "EXCLUDED_TABLES",
    "KEEP_AUTOMATIC",
    "KEEP_MANUAL",
    "SNAPSHOT_TABLES",
    "CheckpointPolicy",
    "SnapshotKind",
    "SnapshotTable",
    "checkpoint_reason",
    "policy_for",
]


class SnapshotKind(StrEnum):
    """D'où vient un point de restauration."""

    #: Pris par l'application avant une étape.
    AUTO = "AUTO"
    #: Demandé depuis l'écran, avec un libellé.
    MANUAL = "MANUAL"
    #: Pris juste avant une restauration — c'est lui qui la rend réversible.
    BEFORE_RESTORE = "BEFORE_RESTORE"


class CheckpointPolicy(StrEnum):
    """Ce qu'une route d'écriture vaut, vis-à-vis des points de restauration."""

    STEP = "STEP"
    EDIT = "EDIT"
    NONE = "NONE"


#: L'intervalle minimal entre deux points pris pour des retouches.
EDIT_INTERVAL = dt.timedelta(minutes=5)

#: Combien de points automatiques une campagne garde. Au-delà, les plus anciens
#: partent : garder tout ferait grossir la base à chaque import d'un jour J qui
#: en compte des dizaines.
KEEP_AUTOMATIC = 60

#: Combien de points demandés à la main. Ils ne sont jamais chassés par les
#: automatiques : celui qui en a posé un a dit qu'il y tenait.
KEEP_MANUAL = 20


@dataclass(frozen=True, slots=True)
class SnapshotTable:
    """Une table dont les lignes font partie de l'état d'une campagne.

    :ivar name: le nom de la table.
    :ivar parent: pour une table qui ne porte pas ``campaign_id`` — elle
        appartient à la campagne par celle-ci.
    :ivar parent_key: la colonne qui désigne la ligne parente.
    """

    name: str
    parent: str = ""
    parent_key: str = ""

    def where(self, parameter: str = "%(campaign_id)s") -> str:
        """La clause qui restreint la table aux lignes de la campagne."""
        if not self.parent:
            return f"t.campaign_id = {parameter}"
        return (
            f"t.{self.parent_key} IN "
            f"(SELECT p.id FROM {self.parent} p WHERE p.campaign_id = {parameter})"
        )


#: Les tables d'une campagne, **dans l'ordre où elles se réécrivent** : une
#: table vient après celles que ses contraintes désignent. La restauration les
#: vide dans l'ordre inverse.
SNAPSHOT_TABLES: tuple[SnapshotTable, ...] = (
    # Référentiels
    SnapshotTable("warehouse"),
    SnapshotTable("location"),
    SnapshotTable("item"),
    SnapshotTable("bom_link"),
    SnapshotTable("threshold"),
    SnapshotTable("manager"),
    SnapshotTable("warehouse_manager"),
    SnapshotTable("item_portfolio"),
    SnapshotTable("item_product"),
    # GENERIQUE : zones, feuilles, lignes, arbitrages
    SnapshotTable("zone"),
    SnapshotTable("count_sheet"),
    SnapshotTable("count_sheet_line"),
    SnapshotTable("arbitration"),
    SnapshotTable("scan_job"),
    # Journaux de comptage et journaux ERP
    SnapshotTable("count_journal"),
    SnapshotTable("count_journal_line"),
    SnapshotTable("erp_journal"),
    SnapshotTable("erp_journal_scope"),
    SnapshotTable("erp_journal_line"),
    SnapshotTable("early_count_drift"),
    # Référence de stock et chargements
    SnapshotTable("book_stock"),
    SnapshotTable("campaign_backflush"),
    SnapshotTable("import_batch"),
    # Consolidation
    SnapshotTable("consolidation_run"),
    SnapshotTable("consolidation_line", parent="consolidation_run", parent_key="run_id"),
    SnapshotTable("wip_breakdown", parent="consolidation_run", parent_key="run_id"),
    # Analyse
    SnapshotTable("adjustment_line"),
    SnapshotTable("variance_analysis"),
    SnapshotTable("variance_cause"),
)

#: Table → pourquoi elle n'entre pas dans un point de restauration.
EXCLUDED_TABLES: dict[str, str] = {
    "campaign":
        "gardée à part : sa ligne se met à jour, elle ne se supprime pas — la "
        "supprimer emporterait la piste d'audit et les points eux-mêmes",
    "audit_event":
        "la piste d'audit dit ce qui a été fait, restauration comprise ; la "
        "ramener en arrière effacerait la trace de ce qu'on défait",
    "campaign_snapshot": "les points de restauration eux-mêmes",
    "campaign_snapshot_table": "les points de restauration eux-mêmes",
    "campaign_snapshot_blob": "les points de restauration eux-mêmes",
    "schema_migration": "l'état du schéma, pas d'une campagne",
    "assignable_cause": "référentiel commun à toutes les campagnes",
    "evidence_blob":
        "les pièces archivées — scans, fichiers chargés — sont des preuves : "
        "elles ne se réécrivent pas, et leur taille n'a rien à faire ici",
    "erp_base_article": "copie locale de l'ERP, commune à toutes les campagnes",
    "erp_bom": "copie locale de l'ERP, commune à toutes les campagnes",
    "erp_ecart_backflush": "copie locale de l'ERP, commune à toutes les campagnes",
    "erp_mouvements": "copie locale de l'ERP, commune à toutes les campagnes",
    "erp_stock_snapshot": "copie locale de l'ERP, commune à toutes les campagnes",
    "stock_flow_run":
        "la réconciliation des flux compare deux campagnes et n'entre dans les "
        "chiffres d'aucune : elle vit dans ses propres tables, ouvertes même "
        "après clôture",
    "stock_flow_erp": "voir stock_flow_run",
    "stock_flow_input": "voir stock_flow_run",
}

#: Les colonnes de la ligne ``campaign`` qu'une restauration remet.
#:
#: Pas son identité — identifiant, code, libellé, créateur : ce n'est pas un
#: état, et remettre un ancien code pourrait heurter celui d'une campagne créée
#: depuis. Tout ce qui décide de ce qu'on peut y faire, en revanche, y est : la
#: phase d'abord, puis les dates de gel et les paramètres.
CAMPAIGN_ROW_COLUMNS: tuple[str, ...] = (
    "count_date",
    "status",
    "config",
    "referentials_frozen_at",
    "book_stock_frozen_at",
    "counting_frozen_at",
    "closed_at",
    "published_at",
    "general_count_opened_at",
    "journals_imported_at",
    "engine_version",
)


# --------------------------------------------------------------------------- #
# Quels gestes
# --------------------------------------------------------------------------- #

#: Les retouches : une ligne, une feuille, un réglage. Un point au plus par
#: :data:`EDIT_INTERVAL`.
EDIT_ROUTES: frozenset[str] = frozenset({
    "update_settings",
    "update_item",
    "delete_item",
    "update_bom_link",
    "delete_bom_link",
    "upsert_line",
    "delete_line",
    "create_zone",
    "set_zone_blank_rows",
    "rename_zone",
    "set_section_labels",
    "set_zone_closure",
    "upsert_sheet_lines",
    "delete_sheet_line",
    "refresh_arbitrations",
    "decide_arbitration",
    "save_managers",
    "save_analysis",
    "delete_adjustment",
})

#: Route → pourquoi elle ne prend pas de point.
UNTRACKED_ROUTES: dict[str, str] = {
    "delete_campaign": "la campagne disparaît, et ses points avec elle",
    "table_export": "lecture : un classeur rendu, rien d'écrit",
    "ask": "lecture : une question posée à l'assistant",
    "ask_with_files": "lecture : une question posée à l'assistant",
    # Le référentiel des causes est commun à toutes les campagnes : il n'entre
    # pas dans l'état d'une campagne — voir EXCLUDED_TABLES — et une cause
    # ajoutée n'est jamais retirée par un retour en arrière.
    "create_cause": "référentiel des causes : commun à toutes les campagnes",
    "update_cause": "référentiel des causes : commun à toutes les campagnes",
    "create_snapshot": "c'est la prise d'un point",
    "restore_snapshot": "la restauration prend le sien, étiqueté comme tel",
    "delete_snapshot": "ne touche qu'aux points eux-mêmes",
    # La réconciliation des flux écrit dans ses propres tables, qui n'entrent
    # pas dans l'état gardé — voir EXCLUDED_TABLES.
    "open_run": "réconciliation des flux : hors de l'état gardé",
    "delete_run": "réconciliation des flux : hors de l'état gardé",
    "refresh_erp": "réconciliation des flux : hors de l'état gardé",
    "refresh_movements": "réconciliation des flux : hors de l'état gardé",
    "refresh_all": "réconciliation des flux : hors de l'état gardé",
    "skip_scrap": "réconciliation des flux : hors de l'état gardé",
    "load_file": "réconciliation des flux : hors de l'état gardé",
    "load_paste": "réconciliation des flux : hors de l'état gardé",
    "load_rows": "réconciliation des flux : hors de l'état gardé",
    "save_inputs": "réconciliation des flux : hors de l'état gardé",
    "save_erp_rows": "réconciliation des flux : hors de l'état gardé",
}

#: Les étapes : un point avant, à chaque fois. Nommées plutôt que déduites,
#: pour que classer une route soit un geste — voir le contrôle qui exige que
#: chaque route d'écriture figure dans l'une des trois listes.
STEP_ROUTES: frozenset[str] = frozenset({
    "transition",
    "update_thresholds",
    "import_file",
    "replay_import",
    "import_paste",
    "import_erp",
    "import_from_campaign",
    "import_rows",
    "set_item_exclusions",
    "set_bom_activation",
    "freeze_book_stock",
    "set_status",
    "delete_journals",
    "set_location_status",
    "declare_scope",
    "unseal_journal",
    "create_zones",
    "set_zone_passes",
    "set_zone_negative",
    "delete_zones",
    "delete_sheet_lines",
    "extract_scan",
    "extract_multi_scan",
    "decide_arbitrations",
    "run_consolidation",
    "reclassify_wip",
    "assign_warehouses",
    "assign_zones",
    "clear_all_portfolios",
    "clear_all_products",
    "save_analyses",
    "suggest_causes",
    "upsert_adjustments",
})


def policy_for(route_name: str) -> CheckpointPolicy:
    """Ce que vaut la route *route_name*.

    Une route inconnue est une étape : le défaut prudent.
    """
    if route_name in UNTRACKED_ROUTES:
        return CheckpointPolicy.NONE
    if route_name in EDIT_ROUTES:
        return CheckpointPolicy.EDIT
    return CheckpointPolicy.STEP


def checkpoint_reason(summary: str, detail: str = "") -> str:
    """Le libellé d'un point pris avant un geste.

    Il dit ce qu'on **s'apprêtait** à faire : c'est ce qu'on cherche dans la
    liste — « juste avant d'importer les journaux » — et c'est la seule chose
    qu'on sache à ce moment-là, le geste n'ayant pas encore eu lieu.
    """
    what = (summary or "une modification").strip().rstrip(".")
    what = what[:1].lower() + what[1:]
    return f"Avant : {what}" + (f" — {detail.strip()}" if detail.strip() else "")
