-- =============================================================================
-- 036 — Les points de restauration d'une campagne
-- -----------------------------------------------------------------------------
-- L'application n'avait aucun retour en arrière. Une ligne mise à jour en place
-- ne garde pas son image d'avant, un journal supprimé part avec ses lignes, et
-- le cycle de vie n'avance que dans un sens. Le seul recours était le fichier
-- d'origine — rejouer un chargement — et il ne couvrait ni un collage, ni une
-- saisie, ni un changement de phase.
--
-- Vu en vrai : une campagne passée en analyse trop tôt, des journaux chargés
-- par erreur, des emplacements retirés. Il a fallu restaurer la **base
-- entière** à un instant passé pour en sortir — toutes les campagnes avec elle,
-- et dans la seule fenêtre que la plateforme garde.
--
-- Ce que ces tables gardent : l'état complet d'**une** campagne, pris avant
-- chaque étape — un import, quelle qu'en soit la source, un changement de
-- phase, une consolidation, une suppression en lot — et de quoi y revenir.
--
-- Trois tables, et la troisième est ce qui rend l'ensemble tenable
-- ----------------------------------------------------------------
-- `campaign_snapshot` est le point lui-même : quand, qui, avant quoi, et la
-- ligne de la campagne telle qu'elle était.
--
-- `campaign_snapshot_table` dit, pour chaque table de la campagne, **quel
-- contenu** elle avait — par son empreinte.
--
-- `campaign_snapshot_blob` porte le contenu, une fois par empreinte. Un import
-- de journaux ne change ni les articles, ni les nomenclatures, ni le stock
-- ERP : sans ce partage, chaque point recopierait tout le référentiel pour
-- garder trois tables qui ont bougé. Avec lui, une table inchangée d'un point
-- à l'autre n'est stockée qu'une fois.
--
-- Le contenu est un tableau JSON des lignes, pas une copie typée de chaque
-- table : quarante tables miroirs seraient quarante schémas à faire évoluer
-- avec le modèle, et la première migration oubliée rendrait une restauration
-- fausse sans le dire. Le JSON se relit par `jsonb_populate_recordset` contre
-- la table **telle qu'elle est le jour de la restauration**.
--
-- Ce qui n'y entre pas
-- --------------------
-- La piste d'audit. Elle dit ce qui a été fait, restauration comprise ; la
-- ramener en arrière effacerait la trace de ce qu'on défait.
--
-- Idempotent : rejouable sans effet de bord.
-- =============================================================================

SET search_path TO inventory, public;

CREATE TABLE IF NOT EXISTS campaign_snapshot (
    id               UUID PRIMARY KEY,
    campaign_id      UUID        NOT NULL REFERENCES campaign (id) ON DELETE CASCADE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by       TEXT        NOT NULL DEFAULT '',
    -- AUTO : pris par l'application avant une étape. MANUAL : demandé depuis
    -- l'écran. BEFORE_RESTORE : pris juste avant une restauration, pour que la
    -- restauration elle-même se défasse.
    kind             TEXT        NOT NULL DEFAULT 'AUTO'
        CHECK (kind IN ('AUTO', 'MANUAL', 'BEFORE_RESTORE')),
    -- Ce que l'on s'apprêtait à faire : « Avant : Importer un fichier… ».
    reason           TEXT        NOT NULL DEFAULT '',
    -- La phase de la campagne à cet instant, pour la liste : c'est d'abord
    -- elle qu'on cherche (« quand j'étais encore en comptage »).
    campaign_status  TEXT        NOT NULL DEFAULT '',
    -- La ligne `campaign` d'alors — statut, paramètres, dates de gel.
    campaign_row     JSONB       NOT NULL DEFAULT '{}'::jsonb,
    -- L'empreinte de l'état entier. Deux points de même empreinte sont le même
    -- état : le second n'est pas créé.
    signature        TEXT        NOT NULL DEFAULT '',
    row_count        BIGINT      NOT NULL DEFAULT 0
);

-- « Les points de cette campagne, du plus récent au plus ancien » : la liste de
-- l'écran, et la lecture du dernier point avant d'en prendre un nouveau.
CREATE INDEX IF NOT EXISTS campaign_snapshot_campaign_idx
    ON campaign_snapshot (campaign_id, created_at DESC);

CREATE TABLE IF NOT EXISTS campaign_snapshot_blob (
    campaign_id   UUID        NOT NULL REFERENCES campaign (id) ON DELETE CASCADE,
    table_name    TEXT        NOT NULL,
    content_hash  TEXT        NOT NULL,
    row_count     BIGINT      NOT NULL DEFAULT 0,
    rows          JSONB       NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (campaign_id, table_name, content_hash)
);

CREATE TABLE IF NOT EXISTS campaign_snapshot_table (
    snapshot_id   UUID   NOT NULL REFERENCES campaign_snapshot (id) ON DELETE CASCADE,
    table_name    TEXT   NOT NULL,
    content_hash  TEXT   NOT NULL,
    row_count     BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (snapshot_id, table_name)
);

-- Le ménage des contenus que plus aucun point ne cite passe par cette lecture.
CREATE INDEX IF NOT EXISTS campaign_snapshot_table_hash_idx
    ON campaign_snapshot_table (table_name, content_hash);
