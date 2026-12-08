/**
 * Les causes d'un écart, côté écran : ce qu'on accepte, et comment on les lit.
 *
 * Un écart porte jusqu'à trois causes, chacune avec son commentaire et, si on
 * sait la chiffrer, sa part. Les règles sont celles du serveur
 * (`inventory.domain.causes`) ; elles sont redites ici pour que la fenêtre
 * signale une erreur **avant** l'envoi, sur le champ fautif, plutôt qu'après
 * un aller-retour. Le serveur reste celui qui tranche.
 */

import { api } from './api'
import type { AssignableCause, CauseShare } from './types'

/** Combien de causes un écart peut porter. */
export const MAX_CAUSES = 3

/** Une cause en cours de saisie : la part est encore le texte du champ. */
export interface CauseDraft {
  causeCode: string
  comment: string
  /** Le texte saisi — vide quand la part n'est pas chiffrée. */
  sharePct: string
}

export const EMPTY_DRAFT: CauseDraft = { causeCode: '', comment: '', sharePct: '' }

/** Les causes d'un écart, prêtes à être éditées. Toujours au moins une ligne. */
export function toDrafts(causes: CauseShare[] | null | undefined): CauseDraft[] {
  const drafts = (causes ?? []).map((cause) => ({
    causeCode: cause.causeCode,
    comment: cause.comment,
    sharePct: cause.sharePct == null ? '' : String(cause.sharePct),
  }))
  return drafts.length > 0 ? drafts : [{ ...EMPTY_DRAFT }]
}

/** Le nombre que porte un champ de part, ou `null` s'il est vide. */
function parseShare(text: string): number | null {
  const cleaned = text.trim().replace(',', '.').replace('%', '').trim()
  return cleaned === '' ? null : Number(cleaned)
}

/**
 * Ce qui part au serveur : les lignes où une cause est choisie, dans l'ordre.
 *
 * Une ligne sans cause n'est pas une cause — c'est une ligne qu'on a ouverte
 * et pas remplie.
 */
export function fromDrafts(drafts: CauseDraft[]): CauseShare[] {
  return drafts
    .filter((draft) => draft.causeCode !== '')
    .map((draft) => ({
      causeCode: draft.causeCode,
      comment: draft.comment.trim(),
      sharePct: parseShare(draft.sharePct),
    }))
}

/**
 * Ce qui empêche d'enregistrer. Liste vide : rien.
 *
 * Tous les problèmes d'un coup, pas le premier : corriger une erreur pour en
 * découvrir une seconde est ce qui fait abandonner un formulaire.
 */
export function causeProblems(drafts: CauseDraft[]): string[] {
  const problems: string[] = []
  const seen = new Set<string>()
  let total = 0
  drafts.forEach((draft, index) => {
    const rank = index + 1
    if (draft.causeCode === '') {
      // Une part ou un commentaire sur une ligne sans cause seraient perdus à
      // l'envoi sans que rien ne le dise — sauf sur la première, dont le
      // commentaire est celui de l'écart.
      if (draft.sharePct.trim() !== '' || (index > 0 && draft.comment.trim() !== '')) {
        problems.push(`Cause n°${rank} : choisissez une cause, ou videz la ligne.`)
      }
      return
    }
    if (seen.has(draft.causeCode)) {
      problems.push(`Cause n°${rank} : « ${draft.causeCode} » est déjà retenue pour cet écart.`)
    }
    seen.add(draft.causeCode)
    const share = parseShare(draft.sharePct)
    if (share !== null) {
      if (!Number.isFinite(share) || share <= 0 || share > 100) {
        problems.push(`Cause n°${rank} : la part doit être comprise entre 0 et 100 %.`)
      } else {
        total += share
      }
    }
  })
  // Une tolérance d'un millième : 33,3 + 33,3 + 33,4 doit faire cent, et la
  // somme en virgule flottante donne 100,00000000000001.
  if (total > 100.0005) {
    problems.push(`Les parts totalisent ${formatShare(total)} % : elles ne peuvent pas dépasser 100 %.`)
  }
  return problems
}

/** Une part, telle qu'on l'écrit : « 60 », « 33,3 ». */
export function formatShare(value: number): string {
  return value.toLocaleString('fr-FR', { maximumFractionDigits: 2 })
}

/**
 * Les causes d'un écart quand on en change la **principale** depuis une grille.
 *
 * La grille des causes garde sa liste déroulante par ligne : c'est le geste le
 * plus rapide, et la plupart des écarts n'ont qu'une cause. Mais envoyer « une
 * cause, un commentaire » pour une ligne qui en portait trois effacerait les
 * deux autres sans rien dire. Ce qui part est donc toujours la liste entière :
 * la nouvelle principale, puis les autres telles qu'elles étaient.
 *
 * Retirer la principale — « non affectée » — retire **toutes** les causes :
 * c'est ce que le choix affiche, et faire remonter la deuxième à sa place
 * poserait une cause que personne n'a choisie pour principale.
 */
export function withPrincipal(
  existing: CauseShare[] | null | undefined,
  causeCode: string | null,
  comment: string,
): CauseShare[] {
  if (!causeCode) return []
  const current = existing ?? []
  const first = current[0]
  return [
    {
      causeCode,
      comment,
      // La part reste attachée au rang, pas à la cause qui l'occupait : on
      // corrige *laquelle* explique 60 % de l'écart, pas combien.
      sharePct: first?.sharePct ?? null,
    },
    ...current.slice(1).filter((cause) => cause.causeCode !== causeCode),
  ]
}

/**
 * Les causes d'un écart sur une ligne : « 3 — Écarts expéditions (60 %) · 7 ».
 *
 * Le libellé n'est donné que pour la première : au-delà, la cellule déborde,
 * et le code suffit à qui connaît son référentiel — l'infobulle dit le reste.
 */
export function causesSummary(
  causes: CauseShare[] | null | undefined,
  referential: AssignableCause[] = [],
): string {
  const labels = new Map(referential.map((cause) => [cause.code, cause.label]))
  return (causes ?? [])
    .map((cause, index) => {
      const label = index === 0 ? labels.get(cause.causeCode) : undefined
      const share = cause.sharePct == null ? '' : ` (${formatShare(cause.sharePct)} %)`
      return `${cause.causeCode}${label ? ` — ${label}` : ''}${share}`
    })
    .join(' · ')
}

/**
 * Enregistrer les causes choisies dans la fenêtre, sur une ligne ou sur un lot.
 *
 * Les deux vues qui ouvrent la fenêtre passent par ici, pour que la règle soit
 * la même des deux côtés : **une ligne** est écrite telle qu'elle est à l'écran
 * — un commentaire vidé est effacé ; **un lot** laisse en place les
 * commentaires que la fenêtre, ouverte à blanc, n'a pas remplacés.
 *
 * Les deux routes existaient ; une seule servait, celle du lot, et vider le
 * commentaire d'une ligne ne l'effaçait donc pas.
 */
export function saveCauses(
  campaignId: string,
  itemNumbers: string[],
  causes: CauseShare[],
  comment: string,
): Promise<{ updated: number }> {
  if (itemNumbers.length === 1) {
    return api
      .saveVarianceAnalysis(campaignId, itemNumbers[0]!, {
        causes,
        comment,
        accepted: causes.length > 0,
      })
      .then(() => ({ updated: 1 }))
  }
  return api.saveVarianceCauses(campaignId, { itemNumbers, causes, comment })
}
