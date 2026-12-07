"""Revenir en arrière : les points de restauration d'une campagne.

L'application n'avait aucun retour en arrière. Une campagne passée en analyse
trop tôt, des journaux chargés par erreur, des emplacements retirés : il a fallu
restaurer la base entière à un instant passé pour en sortir.

Elle garde maintenant l'état complet d'une campagne avant chaque étape, et sait
y revenir. Ce que ces contrôles fixent :

* **l'état revient exactement** — toutes les tables, la phase, les dates de gel
  — quelle que soit la façon dont la campagne en est sortie : import d'un
  fichier, **collage**, saisie, suppression, changement de phase ;
* la piste d'audit, elle, ne revient jamais ;
* une restauration se défait ;
* un point n'est pris que pour un état nouveau, et les retouches n'en prennent
  qu'un toutes les cinq minutes ;
* **toute** route d'écriture d'une campagne passe par la prise d'un point, et
  chacune est classée — c'est le contrôle qui compte le plus : un geste qu'on
  ne peut pas défaire est toujours celui qu'on a oublié de brancher ;
* **toute** table du schéma est soit gardée, soit nommément écartée.
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from inventory.domain import snapshots as regles
from inventory.domain.enums import CampaignStatus, JournalStatus, LocationStatus
from inventory.domain.models import LocationKey
from inventory.domain.snapshots import (
    EDIT_ROUTES,
    EXCLUDED_TABLES,
    SNAPSHOT_TABLES,
    STEP_ROUTES,
    UNTRACKED_ROUTES,
    CheckpointPolicy,
    checkpoint_reason,
    policy_for,
)
from inventory.errors import NotFoundError, PermissionDeniedError

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "jeu-simple"
JOURNAUX = (
    "03a-journal-CPT-MAG-01.csv",
    "03b-journal-CPT-MAG-02.csv",
    "03c-journal-CPT-ATL-01.csv",
)
ENTETE = (
    "Journal ERP\tDate de comptage\tEntrepôt\tEmplacement\tNuméro d'article\t"
    "Stock ERP\tQuantité comptée\tUnité\tEst posté ERP\tType de journal"
)


# --------------------------------------------------------------------------- #
# 1. Les règles, sans base
# --------------------------------------------------------------------------- #


class TestCeQueVautUneRoute:
    @pytest.mark.parametrize(
        "route",
        ["import_file", "import_paste", "import_erp", "transition",
         "delete_journals", "run_consolidation", "set_location_status"],
    )
    def test_une_etape_prend_un_point_a_chaque_fois(self, route):
        assert policy_for(route) is CheckpointPolicy.STEP

    @pytest.mark.parametrize("route", ["upsert_line", "upsert_sheet_lines", "update_item"])
    def test_une_retouche_est_espacee(self, route):
        assert policy_for(route) is CheckpointPolicy.EDIT

    @pytest.mark.parametrize("route", ["table_export", "ask", "restore_snapshot"])
    def test_ce_qui_n_ecrit_rien_n_en_prend_pas(self, route):
        assert policy_for(route) is CheckpointPolicy.NONE

    def test_une_route_inconnue_est_une_etape(self):
        """Le défaut prudent : mieux vaut un point de trop qu'un geste perdu."""
        assert policy_for("une_route_ecrite_demain") is CheckpointPolicy.STEP

    def test_les_trois_listes_ne_se_recouvrent_pas(self):
        assert not STEP_ROUTES & EDIT_ROUTES
        assert not STEP_ROUTES & set(UNTRACKED_ROUTES)
        assert not EDIT_ROUTES & set(UNTRACKED_ROUTES)


class TestLeLibelleDUnPoint:
    def test_il_dit_ce_qu_on_s_appretait_a_faire(self):
        assert checkpoint_reason("Changer le statut de la campagne") == (
            "Avant : changer le statut de la campagne"
        )

    def test_il_nomme_la_grille_d_un_import(self):
        assert checkpoint_reason(
            "Importer un collage depuis Excel", "Journaux de comptage"
        ) == "Avant : importer un collage depuis Excel — Journaux de comptage"

    def test_sans_resume_il_reste_lisible(self):
        assert checkpoint_reason("") == "Avant : une modification"


class TestLaListeDesTables:
    def test_aucune_table_n_y_est_deux_fois(self):
        noms = [t.name for t in SNAPSHOT_TABLES]
        assert len(noms) == len(set(noms))

    def test_une_table_gardee_n_est_pas_aussi_ecartee(self):
        assert not {t.name for t in SNAPSHOT_TABLES} & set(EXCLUDED_TABLES)

    def test_une_table_fille_vient_apres_sa_mere(self):
        ordre = {t.name: i for i, t in enumerate(SNAPSHOT_TABLES)}
        for table in SNAPSHOT_TABLES:
            if table.parent:
                assert ordre[table.parent] < ordre[table.name], table.name
                assert table.parent_key

    def test_la_piste_d_audit_n_est_jamais_ramenee_en_arriere(self):
        assert "audit_event" in EXCLUDED_TABLES
        assert "audit_event" not in {t.name for t in SNAPSHOT_TABLES}


# --------------------------------------------------------------------------- #
# 2. Chaque route d'écriture passe par la prise d'un point
# --------------------------------------------------------------------------- #

_WRITES = {"POST", "PUT", "PATCH", "DELETE"}


def _routes_d_ecriture():
    from inventory.api import create_app

    return [
        route for route in create_app().routes
        if (getattr(route, "methods", None) or set()) & _WRITES
        and "{campaign_id}" in route.path
    ]


class TestToutesLesRoutesSontBranchees:
    """La classe de défaut de ce dépôt : écrit, testé, et que rien n'atteint.

    Le service sait prendre un point ; encore faut-il qu'il soit appelé. Le
    brancher sur chaque routeur plutôt que dans chaque cas d'usage sert
    précisément à ce qu'une route nouvelle soit couverte sans y penser — et ce
    contrôle vérifie que c'est bien le cas de **chacune**.
    """

    def test_chaque_route_d_ecriture_depend_de_la_prise_d_un_point(self):
        from inventory.api.deps import checkpoint_before_write

        manquantes = [
            route.name for route in _routes_d_ecriture()
            if checkpoint_before_write not in {
                d.call for d in route.dependant.dependencies
            }
        ]
        assert not manquantes, manquantes

    def test_chaque_route_d_ecriture_est_classee(self):
        """Étape, retouche, ou rien — décidé, pas laissé au défaut.

        Le défaut couvre une route oubliée, mais une route d'écriture nouvelle
        mérite qu'on dise ce qu'elle vaut : c'est ici qu'on vient l'écrire.
        """
        classees = STEP_ROUTES | EDIT_ROUTES | set(UNTRACKED_ROUTES)
        oubliees = sorted({r.name for r in _routes_d_ecriture()} - classees)
        assert not oubliees, oubliees

    def test_les_listes_ne_citent_que_des_routes_qui_existent(self):
        """Une route renommée laisserait son ancien nom classé, et le nouveau
        au défaut — sans que rien ne le dise."""
        reelles = {r.name for r in _routes_d_ecriture()}
        perimees = sorted((STEP_ROUTES | EDIT_ROUTES | set(UNTRACKED_ROUTES)) - reelles)
        assert not perimees, perimees

    def test_chaque_exemption_dit_pourquoi(self):
        assert all(raison.strip() for raison in UNTRACKED_ROUTES.values())
        assert all(raison.strip() for raison in EXCLUDED_TABLES.values())


# --------------------------------------------------------------------------- #
# 3. De bout en bout
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def db():
    from tests.early_count_db import disposable_database

    with disposable_database("inventaire_points_de_restauration") as database:
        yield database


def _etat(db, campaign_id: str) -> dict[str, list[str]]:
    """Tout l'état gardé d'une campagne, table par table, comparable.

    Lu par la base elle-même, ligne par ligne, et trié : deux états égaux
    donnent deux dictionnaires égaux, quel que soit l'ordre physique des lignes.
    """
    out: dict[str, list[str]] = {}
    with db.transaction() as conn:
        for table in SNAPSHOT_TABLES:
            rows = conn.execute(
                f"SELECT to_jsonb(t)::text AS ligne FROM {table.name} t "
                f"WHERE {table.where('%s')}",
                (campaign_id,),
            ).fetchall()
            out[table.name] = sorted(r["ligne"] for r in rows)
        campagne = conn.execute(
            "SELECT (to_jsonb(c) - 'updated_at' - 'row_version')::text AS ligne "
            "FROM campaign c WHERE c.id = %s",
            (campaign_id,),
        ).fetchone()
        out["campaign"] = [campagne["ligne"]]
    return out


def _site(db, *, acteur: str = "demo"):
    from inventory.config import get_settings
    from inventory.services.campaign_service import CampaignService
    from inventory.services.context import ServiceContext
    from inventory.services.counting_service import CountingService
    from inventory.services.import_service import ImportService
    from inventory.services.snapshot_service import SnapshotService

    ctx = ServiceContext(actor=acteur, db=db, settings=get_settings())
    etat = SimpleNamespace(ctx=ctx, db=db)
    etat.campagnes = CampaignService(ctx)
    etat.imports = ImportService(ctx)
    etat.imports.batches.archive = lambda *a, **k: None
    etat.comptage = CountingService(ctx)
    etat.points = SnapshotService(ctx)
    etat.campagne = etat.campagnes.create(
        code=f"PR-{uuid.uuid4().hex[:8]}", label="Points de restauration",
        count_date=dt.date(2026, 12, 4),
    )

    def fichier(importeur, nom: str) -> None:
        importeur(
            etat.campagne, mode="file",
            payload=(FIXTURES / nom).read_bytes(), filename=nom,
        )

    etat.fichier = fichier
    fichier(etat.imports.import_items, "01-articles.csv")
    etat.campagne = etat.campagnes.transition(
        etat.campagne.id, CampaignStatus.COUNTING
    )
    fichier(etat.imports.import_book_stock, "02-stock-erp.csv")
    etat.campagne = etat.imports.freeze_book_stock(etat.campagne)

    etat.etat = lambda: _etat(db, etat.campagne.id)
    etat.recharger = lambda: setattr(
        etat, "campagne", ctx.campaigns.get(etat.campagne.id)
    ) or etat.campagne
    etat.point = lambda raison="Avant : une étape", policy=CheckpointPolicy.STEP: (
        etat.points.checkpoint(etat.campagne, reason=raison, policy=policy)
    )
    etat.revenir = lambda point: (
        etat.points.restore(etat.campagne, point), etat.recharger()
    )[0]
    return etat


@pytest.fixture
def site(db):
    return _site(db)


def _journal(site, cle: str):
    return next(
        j for j in site.ctx.journals.list(site.campagne.id) if str(j.key) == cle
    )


@pytest.mark.postgres
class TestLEtatRevientExactement:
    """Le contrôle central : après le retour, **rien** ne distingue la campagne
    de ce qu'elle était — toutes les tables, la phase, les dates de gel."""

    def test_apres_un_import_de_fichiers(self, site):
        avant = site.etat()
        point = site.point()
        for nom in JOURNAUX:
            site.fichier(site.imports.import_journal_lines, nom)
        assert site.etat() != avant

        site.revenir(point)

        assert site.etat() == avant

    def test_apres_un_collage(self, site):
        """Le cas que le rejeu d'un fichier ne couvrait pas : un collage ne
        laisse aucune pièce à recharger."""
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        avant = site.etat()
        point = site.point()
        site.imports.import_journal_lines(
            site.campagne, mode="paste",
            text=f"{ENTETE}\nCPT-X\t2026-12-04\tMAG\tA01\tS-101\t400\t7\tPCE\tNon\tINVV\n",
        )
        assert site.etat() != avant

        site.revenir(point)

        assert site.etat() == avant

    def test_apres_une_saisie_a_la_main(self, site):
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        journal = _journal(site, "MAG / A01")
        # Remis « en cours » : un journal posté ne se corrige pas à la main.
        site.ctx.journals.set_status(
            site.campagne.id, [journal.id], JournalStatus.IN_PROGRESS, actor="demo"
        )
        avant = site.etat()
        point = site.point()
        ligne = site.ctx.journals.list_lines(journal.id)[0]
        site.comptage.upsert_line(
            site.campagne, journal.id, line_id=ligne.id,
            item_number=ligne.item_number, qty=3,
        )
        assert site.etat() != avant

        site.revenir(point)

        assert site.etat() == avant

    def test_apres_la_suppression_de_journaux(self, site):
        for nom in JOURNAUX:
            site.fichier(site.imports.import_journal_lines, nom)
        avant = site.etat()
        point = site.point()
        site.comptage.delete_journals(
            site.campagne, [_journal(site, "MAG / A01").id]
        )
        assert site.etat() != avant

        site.revenir(point)

        assert site.etat() == avant

    def test_apres_la_desactivation_d_un_emplacement(self, site):
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        avant = site.etat()
        point = site.point()
        site.comptage.set_location_status(
            site.campagne,
            [LocationKey(warehouse_id="MAG", location_id="A01")],
            LocationStatus.DISABLED,
        )
        assert site.etat() != avant

        site.revenir(point)

        assert site.etat() == avant

    def test_apres_un_changement_de_phase(self, site):
        """Le seul moyen de repasser de l'analyse au comptage."""
        for nom in JOURNAUX:
            site.fichier(site.imports.import_journal_lines, nom)
        avant = site.etat()
        point = site.point()
        site.campagne = site.campagnes.transition(
            site.campagne.id, CampaignStatus.ANALYSIS
        )
        assert site.campagne.counting_frozen_at is not None

        site.revenir(point)

        assert site.campagne.status is CampaignStatus.COUNTING
        assert site.campagne.counting_frozen_at is None
        assert site.etat() == avant

    def test_apres_plusieurs_etapes_d_un_coup(self, site):
        """Revenir trois étapes en arrière, pas seulement à la dernière."""
        avant = site.etat()
        point = site.point()
        for nom in JOURNAUX:
            site.point(f"Avant : {nom}")
            site.fichier(site.imports.import_journal_lines, nom)
        site.point("Avant : analyse")
        site.campagne = site.campagnes.transition(
            site.campagne.id, CampaignStatus.ANALYSIS
        )

        site.revenir(point)

        assert site.etat() == avant

    def test_la_campagne_reste_utilisable(self, site):
        """Revenue en comptage, elle accepte de nouveau ce que l'analyse gelait."""
        point = site.point()
        for nom in JOURNAUX:
            site.fichier(site.imports.import_journal_lines, nom)
        site.campagne = site.campagnes.transition(
            site.campagne.id, CampaignStatus.ANALYSIS
        )
        site.revenir(point)

        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        assert "MAG / A01" in {
            str(j.key) for j in site.ctx.journals.list(site.campagne.id)
        }


@pytest.mark.postgres
class TestCeQuiNeRevientPas:
    def test_la_piste_d_audit_garde_tout(self, site):
        point = site.point()
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        avant = len(site.ctx.audit.list(site.campagne.id, limit=500))

        site.revenir(point)

        evenements = site.ctx.audit.list(site.campagne.id, limit=500)
        assert len(evenements) == avant + 1
        retour = next(e for e in evenements if str(e.action) == "RESTORE")
        assert retour.entity_id == point
        assert retour.before["status"] == "COUNTING"
        assert retour.after["snapshotId"] == point

    def test_l_identite_de_la_campagne(self, site):
        """Son code et son libellé ne sont pas un état."""
        point = site.point()
        with site.db.transaction() as conn:
            conn.execute(
                "UPDATE campaign SET label = 'Renommée depuis' WHERE id = %s",
                (site.campagne.id,),
            )
        site.revenir(point)
        assert site.campagne.label == "Renommée depuis"

    def test_une_autre_campagne_n_est_pas_touchee(self, site, db):
        autre = _site(db)
        autre.fichier(autre.imports.import_journal_lines, JOURNAUX[0])
        temoin = autre.etat()

        point = site.point()
        site.fichier(site.imports.import_journal_lines, JOURNAUX[1])
        site.revenir(point)

        assert autre.etat() == temoin


@pytest.mark.postgres
class TestUneRestaurationSeDefait:
    def test_un_point_est_pris_juste_avant(self, site):
        point = site.point()
        for nom in JOURNAUX:
            site.fichier(site.imports.import_journal_lines, nom)
        apres_imports = site.etat()

        rendu = site.revenir(point)
        annulation = rendu["undoSnapshotId"]
        assert annulation and annulation != point
        # Ce que le retour annonce avoir remis : l'état du point, ligne pour
        # ligne — c'est ce chiffre que la piste d'audit garde.
        assert rendu["rows"] == sum(
            len(lignes) for table, lignes in site.etat().items()
            if table != "campaign"
        )
        assert rendu["status"] == "COUNTING"

        site.revenir(annulation)

        assert site.etat() == apres_imports

    def test_il_est_etiquete_comme_tel(self, site):
        point = site.point("Avant : importer les journaux")
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        site.revenir(point)

        dernier = site.points.list(site.campagne)[0]
        assert dernier["kind"] == "BEFORE_RESTORE"
        assert "Avant : importer les journaux" in dernier["reason"]


@pytest.mark.postgres
class TestQuandUnPointEstPris:
    def test_deux_etats_identiques_ne_font_qu_un_point(self, site):
        premier = site.point("Avant : un import refusé")
        second = site.point("Avant : l'import suivant")

        assert second == premier
        assert len(site.points.list(site.campagne)) == 1

    def test_le_point_dit_alors_ce_qu_il_precede_vraiment(self, site):
        """Le geste annoncé n'a rien changé : c'est le suivant qu'il précède."""
        site.point("Avant : un import refusé")
        site.point("Avant : l'import suivant")
        assert site.points.list(site.campagne)[0]["reason"] == (
            "Avant : l'import suivant"
        )

    def test_un_etat_nouveau_fait_un_point_nouveau(self, site):
        premier = site.point()
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        second = site.point()
        assert second != premier
        assert len(site.points.list(site.campagne)) == 2

    def test_un_changement_de_phase_seul_est_un_etat_nouveau(self, site):
        """La phase vit dans la ligne de la campagne, pas dans une table gardée :
        elle doit compter dans l'empreinte, ou le point d'après l'analyse serait
        confondu avec celui d'avant."""
        for nom in JOURNAUX:
            site.fichier(site.imports.import_journal_lines, nom)
        avant = site.point("Avant : passer en analyse")
        site.campagne = site.campagnes.transition(
            site.campagne.id, CampaignStatus.ANALYSIS
        )
        apres = site.point("Avant : la suite")

        assert apres != avant
        assert [p["campaignStatus"] for p in site.points.list(site.campagne)] == [
            "ANALYSIS", "COUNTING",
        ]

    def test_une_retouche_n_en_prend_pas_un_second_tout_de_suite(self, site):
        site.point()
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        assert site.point(policy=CheckpointPolicy.EDIT) is None
        assert len(site.points.list(site.campagne)) == 1

    def test_mais_une_etape_si(self, site):
        site.point()
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        assert site.point(policy=CheckpointPolicy.STEP) is not None
        assert len(site.points.list(site.campagne)) == 2

    def test_une_retouche_en_prend_un_passe_le_delai(self, site):
        premier = site.point()
        with site.db.transaction() as conn:
            conn.execute(
                "UPDATE campaign_snapshot SET created_at = now() - interval '6 minutes' "
                "WHERE id = %s",
                (premier,),
            )
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        assert site.point(policy=CheckpointPolicy.EDIT) not in (None, premier)

    def test_rien_pour_une_route_qui_n_ecrit_pas(self, site):
        assert site.point(policy=CheckpointPolicy.NONE) is None
        assert site.points.list(site.campagne) == []

    def test_rien_pour_qui_ne_peut_pas_ecrire(self, site, db):
        from inventory.config import get_settings
        from inventory.services.context import ServiceContext
        from inventory.services.snapshot_service import SnapshotService

        lecteur = ServiceContext(actor="passant@usine.fr", db=db, settings=get_settings())
        assert SnapshotService(lecteur).checkpoint(
            site.campagne, reason="Avant : rien", policy=CheckpointPolicy.STEP
        ) is None
        assert site.points.list(site.campagne) == []

    def test_rien_sur_une_campagne_cloturee(self, site):
        cloturee = site.campagne.model_copy(update={"status": CampaignStatus.CLOSED})
        assert site.points.checkpoint(
            cloturee, reason="Avant : rien", policy=CheckpointPolicy.STEP
        ) is None

    def test_un_point_qui_echoue_ne_bloque_pas_l_ecriture(self, site, monkeypatch):
        """Un import le jour J ne doit pas tomber parce qu'un point n'a pas pu
        être pris : l'échec est journalisé, le geste continue."""
        def casse(*a, **k):
            raise RuntimeError("base indisponible")

        monkeypatch.setattr(site.ctx.snapshots, "capture", casse)
        assert site.point() is None

    def test_un_point_pose_a_la_main_est_garde_meme_sans_changement(self, site):
        site.point()
        pose = site.points.create(site.campagne, label="Avant de tout casser")
        liste = site.points.list(site.campagne)
        assert [p["kind"] for p in liste] == ["MANUAL", "AUTO"]
        assert pose["reason"] == "Avant de tout casser"

    def test_et_garde_son_libelle(self, site):
        """Un repère posé à la main n'est pas ré-étiqueté par l'étape suivante."""
        site.points.create(site.campagne, label="Mon repère")
        site.point("Avant : une étape qui ne change rien")
        assert site.points.list(site.campagne)[0]["reason"] == "Mon repère"


@pytest.mark.postgres
class TestLeStockageResteTenable:
    def _contenus(self, site, table: str) -> int:
        with site.db.transaction() as conn:
            return conn.execute(
                "SELECT count(*) AS n FROM campaign_snapshot_blob "
                "WHERE campaign_id = %s AND table_name = %s",
                (site.campagne.id, table),
            ).fetchone()["n"]

    def test_une_table_inchangee_n_est_gardee_qu_une_fois(self, site):
        """Un import de journaux ne recopie pas le référentiel articles."""
        site.point()
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        site.point()
        site.fichier(site.imports.import_journal_lines, JOURNAUX[1])
        site.point()

        assert len(site.points.list(site.campagne)) == 3
        assert self._contenus(site, "item") == 1
        assert self._contenus(site, "book_stock") == 1
        assert self._contenus(site, "count_journal_line") == 3

    def test_les_plus_anciens_partent(self, site, monkeypatch):
        from inventory.services import snapshot_service

        monkeypatch.setattr(snapshot_service, "KEEP_AUTOMATIC", 2)
        pris = []
        for nom in JOURNAUX:
            pris.append(site.point(f"Avant : {nom}"))
            site.fichier(site.imports.import_journal_lines, nom)

        gardes = [p["id"] for p in site.points.list(site.campagne)]
        assert gardes == [pris[2], pris[1]]

    def test_leurs_contenus_orphelins_avec_eux(self, site, monkeypatch):
        from inventory.services import snapshot_service

        monkeypatch.setattr(snapshot_service, "KEEP_AUTOMATIC", 1)
        for nom in JOURNAUX:
            site.point(f"Avant : {nom}")
            site.fichier(site.imports.import_journal_lines, nom)

        assert self._contenus(site, "count_journal_line") == 1

    def test_un_point_pose_a_la_main_n_est_pas_chasse(self, site, monkeypatch):
        from inventory.services import snapshot_service

        monkeypatch.setattr(snapshot_service, "KEEP_AUTOMATIC", 1)
        repere = site.points.create(site.campagne, label="À garder")
        for nom in JOURNAUX:
            site.point(f"Avant : {nom}")
            site.fichier(site.imports.import_journal_lines, nom)

        assert repere["id"] in {p["id"] for p in site.points.list(site.campagne)}

    def test_les_points_poses_a_la_main_ont_leur_propre_quota(self, site, monkeypatch):
        from inventory.services import snapshot_service

        monkeypatch.setattr(snapshot_service, "KEEP_MANUAL", 1)
        site.points.create(site.campagne, label="Premier repère")
        dernier = site.points.create(site.campagne, label="Second repère")

        assert [p["id"] for p in site.points.list(site.campagne)] == [dernier["id"]]

    def test_supprimer_un_point_retire_ce_qu_il_etait_seul_a_citer(self, site):
        premier = site.point()
        site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
        site.point()

        site.points.delete(site.campagne, premier)

        assert premier not in {p["id"] for p in site.points.list(site.campagne)}
        assert self._contenus(site, "count_journal_line") == 1
        assert self._contenus(site, "item") == 1


@pytest.mark.postgres
class TestQuiPeutRevenirEnArriere:
    def _contexte(self, db, acteur: str):
        from inventory.config import get_settings
        from inventory.services.context import ServiceContext
        from inventory.services.snapshot_service import SnapshotService

        return SnapshotService(
            ServiceContext(actor=acteur, db=db, settings=get_settings())
        )

    def test_pas_un_lecteur(self, site, db):
        point = site.point()
        with pytest.raises(PermissionDeniedError):
            self._contexte(db, "passant@usine.fr").restore(site.campagne, point)

    def test_le_point_d_une_autre_campagne_est_introuvable(self, site, db):
        """L'identifiant vient de l'URL : il ne doit pas suffire."""
        autre = _site(db)
        etranger = autre.point()
        avant = site.etat()
        with pytest.raises(NotFoundError):
            site.points.restore(site.campagne, etranger)
        assert site.etat() == avant

    def test_un_point_inconnu(self, site):
        with pytest.raises(NotFoundError):
            site.points.restore(site.campagne, str(uuid.uuid4()))

    def _cloturer(self, site) -> None:
        with site.db.transaction() as conn:
            conn.execute(
                "UPDATE campaign SET status = 'CLOSED', closed_at = now() WHERE id = %s",
                (site.campagne.id,),
            )
        site.recharger()

    def test_une_campagne_cloturee_resiste_a_son_proprietaire(self, site):
        """La clôture rend le dossier immuable : la lever dépasse celui qui
        mène la campagne."""
        point = site.point()
        self._cloturer(site)
        with pytest.raises(PermissionDeniedError):
            site.points.restore(site.campagne, point)
        assert site.recharger().status is CampaignStatus.CLOSED

    def test_mais_pas_a_un_administrateur(self, site, db):
        avant = site.etat()
        point = site.point()
        self._cloturer(site)

        self._contexte(db, "younes.elhachi1@emotors.com").restore(
            site.campagne, point
        )

        assert site.recharger().status is CampaignStatus.COUNTING
        assert site.etat() == avant


@pytest.mark.postgres
class TestLeSchemaPeutAvoirBouge:
    """Un point se relit contre la table **telle qu'elle est le jour du retour**."""

    def test_une_colonne_ajoutee_depuis_prend_sa_valeur_par_defaut(self):
        from tests.early_count_db import disposable_database

        with disposable_database("inventaire_points_schema") as db:
            site = _site(db)
            point = site.point()
            site.fichier(site.imports.import_journal_lines, JOURNAUX[0])
            with db.transaction() as conn:
                conn.execute(
                    "ALTER TABLE item ADD COLUMN ajoutee_depuis TEXT NOT NULL "
                    "DEFAULT 'défaut'"
                )

            site.revenir(point)

            with db.transaction() as conn:
                valeurs = {
                    r["ajoutee_depuis"] for r in conn.execute(
                        "SELECT ajoutee_depuis FROM item WHERE campaign_id = %s",
                        (site.campagne.id,),
                    ).fetchall()
                }
            assert valeurs == {"défaut"}
            assert not site.ctx.journals.list_lines(_journal(site, "MAG / A01").id)


@pytest.mark.postgres
class TestToutLeSchemaEstCouvert:
    """Une table ajoutée demain et oubliée serait laissée dans l'état d'après,
    à côté de toutes les autres ramenées à l'état d'avant."""

    def test_chaque_table_est_gardee_ou_nommement_ecartee(self, db):
        with db.transaction() as conn:
            reelles = {
                r["table_name"] for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = current_schema() "
                    "AND table_type = 'BASE TABLE'"
                ).fetchall()
            }
        declarees = {t.name for t in SNAPSHOT_TABLES} | set(EXCLUDED_TABLES)
        assert reelles - declarees == set(), "tables ni gardées ni écartées"
        assert declarees - reelles == set(), "tables déclarées qui n'existent pas"

    def test_chaque_table_gardee_se_rattache_a_la_campagne(self, db):
        with db.transaction() as conn:
            colonnes: dict[str, set[str]] = {}
            for r in conn.execute(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema()"
            ).fetchall():
                colonnes.setdefault(r["table_name"], set()).add(r["column_name"])
        for table in SNAPSHOT_TABLES:
            if table.parent:
                assert table.parent_key in colonnes[table.name], table.name
            else:
                assert "campaign_id" in colonnes[table.name], table.name

    def test_l_ordre_suit_les_contraintes_de_la_base(self, db):
        """Une table se réécrit après celles que ses contraintes désignent."""
        ordre = {t.name: i for i, t in enumerate(SNAPSHOT_TABLES)}
        with db.transaction() as conn:
            contraintes = conn.execute(
                "SELECT cl.relname AS fille, pr.relname AS mere "
                "FROM pg_constraint con "
                "JOIN pg_class cl ON cl.oid = con.conrelid "
                "JOIN pg_class pr ON pr.oid = con.confrelid "
                "JOIN pg_namespace n ON n.oid = cl.relnamespace "
                "WHERE con.contype = 'f' AND n.nspname = current_schema()"
            ).fetchall()
        for c in contraintes:
            if c["fille"] in ordre and c["mere"] in ordre and c["fille"] != c["mere"]:
                assert ordre[c["mere"]] < ordre[c["fille"]], (c["mere"], c["fille"])

    def test_aucune_table_ecartee_ne_depend_d_une_table_gardee(self, db):
        """Sinon vider la table gardée emporterait ses lignes par cascade, et
        rien ne les remettrait."""
        gardees = {t.name for t in SNAPSHOT_TABLES}
        with db.transaction() as conn:
            contraintes = conn.execute(
                "SELECT cl.relname AS fille, pr.relname AS mere "
                "FROM pg_constraint con "
                "JOIN pg_class cl ON cl.oid = con.conrelid "
                "JOIN pg_class pr ON pr.oid = con.confrelid "
                "JOIN pg_namespace n ON n.oid = cl.relnamespace "
                "WHERE con.contype = 'f' AND n.nspname = current_schema()"
            ).fetchall()
        fautives = [
            (c["fille"], c["mere"]) for c in contraintes
            if c["mere"] in gardees and c["fille"] not in gardees
        ]
        assert not fautives, fautives

    def test_les_colonnes_de_la_campagne_remises_existent(self, db):
        with db.transaction() as conn:
            reelles = {
                r["column_name"] for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'campaign'"
                ).fetchall()
            }
        assert set(regles.CAMPAIGN_ROW_COLUMNS) <= reelles
        # L'identité n'est pas un état.
        assert not {"id", "code", "label", "created_by"} & set(
            regles.CAMPAIGN_ROW_COLUMNS
        )


# --------------------------------------------------------------------------- #
# 4. Par la porte : une requête d'écriture prend bien un point
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def client():
    if not os.environ.get("PGHOST"):
        pytest.skip("PGHOST absent : pas de PostgreSQL pour ce contrôle")
    from fastapi.testclient import TestClient

    from inventory.api import create_app

    with TestClient(create_app()) as running:
        yield running


@pytest.fixture
def campagne_api(client):
    code = f"PR-API-{uuid.uuid4().hex[:6]}"
    cree = client.post(
        "/api/campaigns",
        json={"code": code, "label": "Points — API", "countDate": "2026-12-04"},
    )
    assert cree.status_code in (200, 201), cree.text
    identifiant = cree.json()["id"]
    yield identifiant
    client.delete(f"/api/campaigns/{identifiant}")


@pytest.mark.postgres
class TestParLaPorte:
    def _points(self, client, cid) -> list[dict]:
        reponse = client.get(f"/api/campaigns/{cid}/snapshots")
        assert reponse.status_code == 200, reponse.text
        return reponse.json()

    def test_un_collage_prend_un_point_qui_nomme_la_grille(self, client, campagne_api):
        reponse = client.post(
            f"/api/campaigns/{campagne_api}/import/items/paste",
            json={"text": "Numéro d'article\tNom du produit\nP-1\tVis\n"},
        )
        assert reponse.status_code == 200, reponse.text

        points = self._points(client, campagne_api)
        assert len(points) == 1
        assert points[0]["kind"] == "AUTO"
        from inventory.ingest.contracts import get_contract

        assert points[0]["reason"] == (
            "Avant : importer un collage depuis Excel — "
            + get_contract("items").title
        )
        assert points[0]["campaignStatus"] == "PREPARATION"

    def test_une_lecture_n_en_prend_pas(self, client, campagne_api):
        client.get(f"/api/campaigns/{campagne_api}/overview")
        assert self._points(client, campagne_api) == []

    def test_revenir_par_la_route_remet_l_etat(self, client, campagne_api):
        client.post(
            f"/api/campaigns/{campagne_api}/import/items/paste",
            json={"text": "Numéro d'article\tNom du produit\nP-1\tVis\n"},
        )
        [point] = self._points(client, campagne_api)
        apres = client.get(f"/api/campaigns/{campagne_api}/overview").json()
        assert apres["counts"]["items"] == 1

        reponse = client.post(
            f"/api/campaigns/{campagne_api}/snapshots/{point['id']}/restore"
        )
        assert reponse.status_code == 200, reponse.text
        assert reponse.json()["undoSnapshotId"]

        revenu = client.get(f"/api/campaigns/{campagne_api}/overview").json()
        assert revenu["counts"]["items"] == 0

    def test_poser_un_point_a_la_main(self, client, campagne_api):
        reponse = client.post(
            f"/api/campaigns/{campagne_api}/snapshots", json={"label": "Mon repère"}
        )
        assert reponse.status_code == 200, reponse.text
        assert reponse.json()["kind"] == "MANUAL"
        # Poser un point n'en prend pas un second, automatique, juste avant.
        assert [p["reason"] for p in self._points(client, campagne_api)] == [
            "Mon repère"
        ]
