"""Les points de restauration : garder l'état d'une campagne, et y revenir.

Voir :mod:`inventory.db.repositories` pour les trois règles que
tous les dépôts appliquent.

Tout se fait en SQL, sans jamais faire transiter les lignes par Python : une
campagne réelle porte des centaines de milliers de lignes, et les lire pour les
réécrire coûterait la mémoire du processus et dix fois le temps. La base
agrège, empreint et recopie elle-même.

Les noms de table qui entrent dans ces requêtes viennent **uniquement** de
:data:`inventory.domain.snapshots.SNAPSHOT_TABLES` — une constante du code,
jamais d'une requête.
"""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ...domain.snapshots import (
    CAMPAIGN_ROW_COLUMNS,
    SNAPSHOT_TABLES,
    SnapshotKind,
    SnapshotTable,
)
from ._base import _Base, _NullContext

#: Les colonnes de la ligne ``campaign`` qui bougent sans que l'état change.
#: Les garder dans l'empreinte ferait de deux états identiques deux points.
_VOLATILE_CAMPAIGN_COLUMNS = ("updated_at", "row_version")

_LIST_COLUMNS = (
    "id, campaign_id, created_at, created_by, kind, reason, campaign_status, "
    "signature, row_count"
)


class SnapshotRepository(_Base):
    """Points de restauration d'une campagne."""

    # ---------------------------------------------------------------- lecture

    def list(self, campaign_id: str) -> list[dict[str, Any]]:
        """Les points d'une campagne, du plus récent au plus ancien."""
        return self._fetch_all(
            f"SELECT {_LIST_COLUMNS} FROM campaign_snapshot "
            "WHERE campaign_id = %s ORDER BY created_at DESC, id",
            (campaign_id,),
        )

    def latest(
        self, campaign_id: str, *, conn: psycopg.Connection | None = None
    ) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_LIST_COLUMNS} FROM campaign_snapshot "
            "WHERE campaign_id = %s ORDER BY created_at DESC, id LIMIT 1",
            (campaign_id,),
            conn=conn,
        )

    def get(
        self, campaign_id: str, snapshot_id: str,
        *, conn: psycopg.Connection | None = None,
    ) -> dict[str, Any] | None:
        """Un point — **de cette campagne**.

        Le filtre sur la campagne n'est pas de trop : l'identifiant du point
        vient de l'URL, et restaurer dans une campagne le point d'une autre y
        écrirait les lignes de l'autre.
        """
        return self._fetch_one(
            f"SELECT {_LIST_COLUMNS}, campaign_row FROM campaign_snapshot "
            "WHERE campaign_id = %s AND id = %s",
            (campaign_id, snapshot_id),
            conn=conn,
        )

    def tables_of(
        self, snapshot_id: str, *, conn: psycopg.Connection | None = None
    ) -> dict[str, dict[str, Any]]:
        """Table → empreinte et nombre de lignes, pour un point."""
        rows = self._fetch_all(
            "SELECT table_name, content_hash, row_count "
            "FROM campaign_snapshot_table WHERE snapshot_id = %s",
            (snapshot_id,),
            conn=conn,
        )
        return {str(r["table_name"]): r for r in rows}

    # ------------------------------------------------------------------ prise

    def capture(
        self,
        campaign_id: str,
        *,
        snapshot_id: str,
        actor: str,
        kind: SnapshotKind,
        reason: str,
        conn: psycopg.Connection,
    ) -> dict[str, Any]:
        """Prendre l'état de la campagne. Rend l'empreinte et le nombre de lignes.

        Une table dont le contenu est déjà gardé — même empreinte — n'est pas
        recopiée : seule sa référence l'est. C'est ce qui rend un point bon
        marché quand un import n'a touché que trois tables sur vingt-huit.
        """
        volatile = " ".join(f"- '{c}'" for c in _VOLATILE_CAMPAIGN_COLUMNS)
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "INSERT INTO campaign_snapshot (id, campaign_id, created_by, kind, "
                "reason, campaign_status, campaign_row) "
                f"SELECT %s, c.id, %s, %s, %s, c.status, to_jsonb(c) {volatile} "
                "FROM campaign c WHERE c.id = %s",
                (snapshot_id, actor, str(kind), reason, campaign_id),
            )
            params = {"campaign_id": campaign_id, "snapshot_id": snapshot_id}
            for table in SNAPSHOT_TABLES:
                cur.execute(_capture_sql(table), {**params, "table": table.name})
            cur.execute(
                "UPDATE campaign_snapshot s SET "
                "  signature = md5(s.campaign_row::text || COALESCE(("
                "    SELECT string_agg(t.table_name || ':' || t.content_hash, ','"
                "                      ORDER BY t.table_name)"
                "    FROM campaign_snapshot_table t WHERE t.snapshot_id = s.id), '')),"
                "  row_count = COALESCE((SELECT sum(t.row_count) "
                "    FROM campaign_snapshot_table t WHERE t.snapshot_id = s.id), 0) "
                "WHERE s.id = %s RETURNING signature, row_count",
                (snapshot_id,),
            )
            row = cur.fetchone()
        return {
            "id": snapshot_id,
            "signature": str(row["signature"]) if row else "",
            "row_count": int(row["row_count"]) if row else 0,
        }

    def relabel(
        self, snapshot_id: str, *, reason: str, actor: str,
        conn: psycopg.Connection | None = None,
    ) -> None:
        """Redire ce qu'un point précède, et le dater de maintenant.

        Quand l'état n'a pas bougé depuis le dernier point, le geste qu'il
        annonçait n'a rien changé : c'est celui qui vient qu'il précède.
        """
        self._execute(
            "UPDATE campaign_snapshot SET reason = %s, created_by = %s, "
            "created_at = now() WHERE id = %s",
            (reason, actor, snapshot_id),
            conn=conn,
        )

    def delete(
        self, campaign_id: str, snapshot_id: str,
        *, conn: psycopg.Connection | None = None,
    ) -> int:
        return self._execute(
            "DELETE FROM campaign_snapshot WHERE campaign_id = %s AND id = %s",
            (campaign_id, snapshot_id),
            conn=conn,
        )

    def prune(
        self, campaign_id: str, *, keep_automatic: int, keep_manual: int,
        conn: psycopg.Connection | None = None,
    ) -> int:
        """Retirer les points les plus anciens, puis les contenus orphelins.

        Les points demandés à la main ont leur propre quota : les automatiques,
        bien plus nombreux, ne les chassent jamais.
        """
        owns = conn is None
        ctx = self.db.transaction() if owns else _NullContext(conn)
        removed = 0
        with ctx as connection, connection.cursor(row_factory=dict_row) as cur:
            for manual, keep in ((False, keep_automatic), (True, keep_manual)):
                test = "=" if manual else "<>"
                cur.execute(
                    "DELETE FROM campaign_snapshot WHERE campaign_id = %s "
                    f"AND kind {test} 'MANUAL' AND id NOT IN ("
                    "  SELECT id FROM campaign_snapshot WHERE campaign_id = %s "
                    f"  AND kind {test} 'MANUAL' "
                    "  ORDER BY created_at DESC, id LIMIT %s)",
                    (campaign_id, campaign_id, keep),
                )
                removed += cur.rowcount
            self._collect_garbage(campaign_id, cur)
        return removed

    def collect_garbage(
        self, campaign_id: str, *, conn: psycopg.Connection | None = None
    ) -> int:
        """Retirer les contenus que plus aucun point ne cite."""
        owns = conn is None
        ctx = self.db.transaction() if owns else _NullContext(conn)
        with ctx as connection, connection.cursor(row_factory=dict_row) as cur:
            return self._collect_garbage(campaign_id, cur)

    @staticmethod
    def _collect_garbage(campaign_id: str, cur: psycopg.Cursor) -> int:
        cur.execute(
            "DELETE FROM campaign_snapshot_blob b WHERE b.campaign_id = %s "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM campaign_snapshot_table t "
            "  JOIN campaign_snapshot s ON s.id = t.snapshot_id "
            "  WHERE s.campaign_id = b.campaign_id "
            "    AND t.table_name = b.table_name "
            "    AND t.content_hash = b.content_hash)",
            (campaign_id,),
        )
        return cur.rowcount

    # ----------------------------------------------------------- restauration

    def restore(
        self, campaign_id: str, snapshot_id: str, *, conn: psycopg.Connection
    ) -> dict[str, int]:
        """Remettre la campagne dans l'état du point. Table → lignes remises.

        Dans la transaction de l'appelant, et c'est une exigence : entre le
        moment où les tables sont vidées et celui où elles sont réécrites, la
        campagne n'existe plus. Qu'une erreur survienne là et tout doit revenir.

        Les tables se vident de la dernière à la première et se réécrivent de la
        première à la dernière : c'est l'ordre que leurs contraintes imposent.
        """
        snapshot = self.get(campaign_id, snapshot_id, conn=conn)
        if snapshot is None:
            return {}
        kept = self.tables_of(snapshot_id, conn=conn)
        restored: dict[str, int] = {}
        with conn.cursor(row_factory=dict_row) as cur:
            for table in reversed(SNAPSHOT_TABLES):
                cur.execute(
                    f"DELETE FROM {table.name} AS t WHERE {table.where('%s')}",
                    (campaign_id,),
                )
            for table in SNAPSHOT_TABLES:
                entry = kept.get(table.name)
                # Une table que le point ne connaît pas n'existait pas encore
                # quand il a été pris : elle reste vide, ce qu'elle était.
                if entry is None or not entry["row_count"]:
                    restored[table.name] = 0
                    continue
                columns = self._restorable_columns(
                    cur, table.name, campaign_id, str(entry["content_hash"])
                )
                if not columns:
                    restored[table.name] = 0
                    continue
                listed = ", ".join(f'"{c}"' for c in columns)
                cur.execute(
                    f"INSERT INTO {table.name} ({listed}) "
                    f"SELECT {listed} FROM jsonb_populate_recordset("
                    f"  NULL::{table.name}, "
                    "  (SELECT b.rows FROM campaign_snapshot_blob b "
                    "    WHERE b.campaign_id = %s AND b.table_name = %s "
                    "      AND b.content_hash = %s))",
                    (campaign_id, table.name, entry["content_hash"]),
                )
                restored[table.name] = cur.rowcount
            self._restore_campaign_row(cur, campaign_id, snapshot["campaign_row"])
        return restored

    @staticmethod
    def _restorable_columns(
        cur: psycopg.Cursor, table: str, campaign_id: str, content_hash: str
    ) -> list[str]:
        """Les colonnes à réécrire : celles que le point porte **et** que la
        table a encore.

        Une colonne ajoutée depuis prend sa valeur par défaut ; une colonne
        retirée depuis est ignorée. Lister toutes les colonnes de la table
        aurait écrit ``NULL`` dans les nouvelles — et échoué sur la première qui
        ne l'accepte pas.
        """
        cur.execute(
            "SELECT c.column_name FROM information_schema.columns c "
            "WHERE c.table_schema = current_schema() AND c.table_name = %s "
            "  AND c.is_generated = 'NEVER' "
            "  AND c.column_name IN ("
            "    SELECT jsonb_object_keys(b.rows -> 0) "
            "    FROM campaign_snapshot_blob b "
            "    WHERE b.campaign_id = %s AND b.table_name = %s "
            "      AND b.content_hash = %s) "
            "ORDER BY c.ordinal_position",
            (table, campaign_id, table, content_hash),
        )
        return [str(row["column_name"]) for row in cur.fetchall()]

    @staticmethod
    def _restore_campaign_row(
        cur: psycopg.Cursor, campaign_id: str, campaign_row: dict[str, Any]
    ) -> None:
        """Remettre la phase, les dates de gel et les paramètres.

        Une mise à jour, jamais une suppression suivie d'une insertion :
        supprimer la campagne emporterait sa piste d'audit et ses points.
        """
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'campaign'"
        )
        existing = {str(row["column_name"]) for row in cur.fetchall()}
        columns = [
            c for c in CAMPAIGN_ROW_COLUMNS if c in campaign_row and c in existing
        ]
        if not columns:
            return
        assignments = ", ".join(f'"{c}" = r."{c}"' for c in columns)
        cur.execute(
            f"UPDATE campaign c SET {assignments}, updated_at = now(), "
            "row_version = c.row_version + 1 "
            "FROM jsonb_populate_record(NULL::campaign, %s) r WHERE c.id = %s",
            (Jsonb(campaign_row), campaign_id),
        )


def _capture_sql(table: SnapshotTable) -> str:
    """La requête qui garde le contenu d'une table, et le référence.

    Trois temps en une instruction : agréger les lignes de la campagne en un
    tableau JSON, en prendre l'empreinte, n'écrire le contenu que si cette
    empreinte est neuve. L'ordre par ``ctid`` est ce qui rend l'empreinte
    stable : une table qui n'a pas bougé rend ses lignes dans le même ordre, donc
    le même texte, donc la même empreinte.
    """
    return (
        "WITH d AS ("
        "  SELECT COALESCE(jsonb_agg(to_jsonb(t) ORDER BY t.ctid), '[]'::jsonb) AS rows,"
        "         count(*) AS n "
        f"  FROM {table.name} t WHERE {table.where()}"
        "), h AS ("
        "  SELECT rows, n, md5(rows::text) AS hash FROM d"
        "), b AS ("
        "  INSERT INTO campaign_snapshot_blob "
        "    (campaign_id, table_name, content_hash, row_count, rows) "
        "  SELECT %(campaign_id)s, %(table)s, hash, n, rows FROM h "
        "  ON CONFLICT (campaign_id, table_name, content_hash) DO NOTHING"
        ") "
        "INSERT INTO campaign_snapshot_table "
        "  (snapshot_id, table_name, content_hash, row_count) "
        "SELECT %(snapshot_id)s, %(table)s, hash, n FROM h"
    )
