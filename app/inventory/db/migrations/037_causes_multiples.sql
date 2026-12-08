-- =============================================================================
-- 037 — Plusieurs causes par écart, et un référentiel de causes qui s'allonge
-- -----------------------------------------------------------------------------
-- Un écart portait **une** cause et **un** commentaire, dans `variance_analysis`.
-- La réalité est rarement aussi nette : −412 pièces, c'est souvent un transfert
-- non saisi *et* un rebut non déclaré, et choisir l'une des deux pour le
-- rapport revient à taire l'autre — celle qu'on a tue est justement celle que
-- le plan d'action de la campagne suivante n'adressera pas.
--
-- Cette table porte les causes d'un écart, **jusqu'à trois**, chacune avec son
-- commentaire et, si on sait la chiffrer, sa part de l'écart.
--
-- Pourquoi une table, et pas trois colonnes de plus
-- -------------------------------------------------
-- La répartition des écarts par cause se calcule cause par cause. Avec trois
-- paires de colonnes, chaque lecture — la carte de répartition, l'export, la
-- publication — aurait dû les déplier à sa façon, et la quatrième aurait
-- oublié la troisième paire.
--
-- `variance_analysis` garde sa cause et son commentaire
-- -----------------------------------------------------
-- Ils deviennent le **reflet de la première cause** : tout ce qui les lisait —
-- la clôture, qui exige une cause ou une acceptation par écart matériel, les
-- exports, la publication — continue de lire la même chose, sans qu'il ait
-- fallu réécrire douze lectures pour en changer une. L'écriture, elle, passe
-- par un seul endroit, qui pose les deux.
--
-- La reprise recopie donc chaque cause déjà posée en position 1.
--
-- Le référentiel des causes
-- -------------------------
-- Il était figé à ses quatorze lignes d'origine. On peut maintenant en ajouter
-- depuis l'application ; `is_builtin` distingue celles d'origine, pour que
-- l'écran dise lesquelles viennent du site et lesquelles ont été ajoutées.
--
-- Idempotent : rejouable sans effet de bord.
-- =============================================================================

SET search_path TO inventory, public;

ALTER TABLE assignable_cause
    ADD COLUMN IF NOT EXISTS is_builtin BOOLEAN     NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS updated_by TEXT,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

UPDATE assignable_cause
   SET is_builtin = true
 WHERE code IN ('1','2','3','4','5','6','7','8','9','10','11','12','13','99')
   AND NOT is_builtin;

CREATE TABLE IF NOT EXISTS variance_cause (
    campaign_id  UUID        NOT NULL REFERENCES campaign (id) ON DELETE CASCADE,
    item_number  TEXT        NOT NULL,
    -- 1 est la cause principale, celle que `variance_analysis` reflète.
    position     SMALLINT    NOT NULL CHECK (position BETWEEN 1 AND 3),
    cause_code   TEXT        NOT NULL REFERENCES assignable_cause (code),
    comment      TEXT        NOT NULL DEFAULT '',
    -- La part de l'écart que cette cause explique, en pour cent. Facultative :
    -- on sait souvent *quelles* causes ont joué bien avant de savoir *combien*.
    share_pct    NUMERIC(5, 2)
        CHECK (share_pct IS NULL OR (share_pct > 0 AND share_pct <= 100)),
    updated_by   TEXT,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (campaign_id, item_number, position),
    -- La même cause deux fois sur un écart serait deux lignes à additionner
    -- pour lire une seule part.
    UNIQUE (campaign_id, item_number, cause_code)
);

-- « Tous les écarts qui portent cette cause », posée par la répartition.
CREATE INDEX IF NOT EXISTS variance_cause_code_idx
    ON variance_cause (campaign_id, cause_code);

-- Reprise : chaque cause déjà posée devient la cause n°1 de son écart.
INSERT INTO variance_cause
    (campaign_id, item_number, position, cause_code, comment, updated_by, updated_at)
SELECT a.campaign_id, a.item_number, 1, a.cause_code, a.comment,
       a.updated_by, a.updated_at
  FROM variance_analysis a
 WHERE a.cause_code IS NOT NULL
ON CONFLICT (campaign_id, item_number, position) DO NOTHING;
