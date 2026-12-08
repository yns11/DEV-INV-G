/**
 * Poser les causes d'un écart, depuis l'écran où on le regarde.
 *
 * La cause se décidait dans un seul endroit — la vue Causes — avec une liste
 * déroulante par ligne et aucun commentaire. Or c'est en regardant les chiffres
 * qu'on sait quoi écrire : le stock ERP, le compté, la décomposition qu'on vient
 * d'ouvrir. Faire le tour par un autre écran pour noter ce qu'on vient de
 * comprendre est le meilleur moyen de ne pas le noter.
 *
 * Une fenêtre plutôt qu'une cellule éditable : le commentaire est du texte
 * libre, et une zone de saisie de trois lignes ne tient pas dans une grille qui
 * porte déjà douze colonnes.
 *
 * Jusqu'à trois causes
 * --------------------
 * Un écart est rarement d'une seule pièce : −412, c'est souvent un transfert
 * non saisi *et* un rebut non déclaré. Chaque cause a son commentaire et, si on
 * sait la chiffrer, sa part. La part est facultative — on sait souvent quelles
 * causes ont joué bien avant de savoir combien chacune pèse — et les parts
 * n'ont pas à totaliser cent : ce qui manque est la part pas encore expliquée.
 *
 * Deux usages, une seule fenêtre
 * ------------------------------
 * **Une ligne** — les champs montrent ce qu'elle porte déjà, et l'enregistrement
 * écrit exactement ce qui est affiché. Vider un commentaire l'efface : le champ
 * montrait sa valeur, donc l'effacer est un geste.
 *
 * **Un lot** — les champs s'ouvrent à blanc, puisqu'ils ne peuvent pas montrer
 * vingt valeurs différentes. Un commentaire laissé vide ne touche alors à rien :
 * il veut dire « je n'en parle pas », et la fenêtre le dit en toutes lettres
 * plutôt que de laisser deviner.
 */

import { useState } from 'react'
import {
  MAX_CAUSES,
  EMPTY_DRAFT,
  causeProblems,
  fromDrafts,
  toDrafts,
  type CauseDraft,
} from '../lib/causeShares'
import type { AssignableCause, CauseShare } from '../lib/types'
import { Alert, Button, Field, Modal } from './ui'

export function CauseDialog({
  /** Le nombre de lignes visées. 1 pour une ligne, N pour un lot. */
  count,
  /** Ce que porte la ligne — jamais renseigné pour un lot. */
  initialCauses = [],
  /** Le commentaire de l'écart quand il n'a encore aucune cause. */
  initialComment = '',
  causes,
  title,
  pending = false,
  onSubmit,
  onClose,
}: {
  count: number
  initialCauses?: CauseShare[]
  initialComment?: string
  causes: AssignableCause[]
  title: string
  pending?: boolean
  /**
   * Les causes retenues, dans l'ordre, et le commentaire de la première ligne.
   *
   * Ce commentaire est donné à part parce qu'il existe **même sans cause** : on
   * peut noter ce qu'on a constaté avant de savoir à quoi l'attribuer, et une
   * liste de causes vide ne saurait pas le porter.
   */
  onSubmit: (causes: CauseShare[], comment: string) => void
  onClose: () => void
}) {
  const [drafts, setDrafts] = useState<CauseDraft[]>(() => {
    const initial = toDrafts(initialCauses)
    // Un écart sans cause peut déjà porter un commentaire : il est celui de la
    // première ligne, là où on le retrouvera en choisissant une cause.
    if (initialCauses.length === 0) initial[0]!.comment = initialComment
    return initial
  })
  const batch = count > 1
  const problems = causeProblems(drafts)

  const update = (index: number, patch: Partial<CauseDraft>) =>
    setDrafts((current) =>
      current.map((draft, i) => (i === index ? { ...draft, ...patch } : draft)),
    )
  const remove = (index: number) =>
    setDrafts((current) => {
      const next = current.filter((_, i) => i !== index)
      return next.length > 0 ? next : [{ ...EMPTY_DRAFT }]
    })

  // Une cause désactivée ne se propose plus — mais un écart qui la porte déjà
  // doit continuer de l'afficher, sans quoi l'ouvrir la remplacerait par
  // « non affectée » au premier enregistrement.
  const options = (current: string) =>
    current && !causes.some((cause) => cause.code === current)
      ? [{ code: current, label: 'cause désactivée' }, ...causes]
      : causes

  return (
    <Modal
      title={title}
      onClose={onClose}
      width={640}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Annuler
          </Button>
          <Button
            variant="primary"
            disabled={pending || problems.length > 0}
            onClick={() => onSubmit(fromDrafts(drafts), drafts[0]?.comment.trim() ?? '')}
          >
            {batch ? `Affecter aux ${count} lignes` : 'Enregistrer'}
          </Button>
        </>
      }
    >
      <div className="stack">
        {drafts.map((draft, index) => (
          <fieldset
            key={index}
            className="stack"
            style={{
              gap: 'var(--space-2)',
              border: '1px solid var(--border)',
              borderRadius: 'var(--radius-md)',
              padding: 'var(--space-3)',
              margin: 0,
            }}
          >
            <legend className="subtle" style={{ padding: '0 var(--space-1)' }}>
              {index === 0 ? 'Cause principale' : `Cause n°${index + 1}`}
            </legend>
            <div className="row" style={{ gap: 'var(--space-2)', alignItems: 'flex-end' }}>
              <div style={{ flex: 1 }}>
                <Field label="Cause retenue">
                  <select
                    className="select"
                    aria-label={`Cause n°${index + 1}`}
                    value={draft.causeCode}
                    onChange={(event) => update(index, { causeCode: event.target.value })}
                  >
                    <option value="">— non affectée —</option>
                    {options(draft.causeCode).map((entry) => (
                      <option key={entry.code} value={entry.code}>
                        {entry.code} — {entry.label}
                      </option>
                    ))}
                  </select>
                </Field>
              </div>
              <div style={{ width: 110 }}>
                <Field label="Part (%)">
                  <input
                    className="input num"
                    inputMode="decimal"
                    aria-label={`Part de la cause n°${index + 1}`}
                    placeholder="—"
                    value={draft.sharePct}
                    onChange={(event) => update(index, { sharePct: event.target.value })}
                  />
                </Field>
              </div>
              {drafts.length > 1 && (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Retirer la cause n°${index + 1}`}
                  onClick={() => remove(index)}
                >
                  Retirer
                </Button>
              )}
            </div>
            <Field
              label="Commentaire"
              hint={
                batch
                  ? 'Laissé vide, il ne touche pas aux commentaires déjà écrits sur ces lignes.'
                  : index === 0
                    ? 'Ce qui a été constaté, et ce qu’il reste à faire.'
                    : undefined
              }
            >
              <textarea
                className="input"
                rows={index === 0 ? 3 : 2}
                aria-label={`Commentaire de la cause n°${index + 1}`}
                value={draft.comment}
                placeholder={
                  batch
                    ? 'Le même commentaire sur les lignes sélectionnées…'
                    : 'Palette retrouvée en zone B, à recompter…'
                }
                onChange={(event) => update(index, { comment: event.target.value })}
              />
            </Field>
          </fieldset>
        ))}

        {drafts.length < MAX_CAUSES && (
          <div>
            <Button
              size="sm"
              onClick={() => setDrafts((current) => [...current, { ...EMPTY_DRAFT }])}
            >
              Ajouter une cause
            </Button>
            <span className="subtle" style={{ marginLeft: 'var(--space-2)' }}>
              {MAX_CAUSES} au plus par écart.
            </span>
          </div>
        )}

        <span className="subtle">
          La part est facultative. Les causes sans part se partagent ce que les autres
          laissent ; si toutes sont chiffrées, ce qui manque pour atteindre 100&nbsp;%
          reste «&nbsp;non affecté&nbsp;» dans la répartition.
        </span>

        {problems.length > 0 && (
          <Alert tone="danger" title="À corriger avant d’enregistrer">
            <ul style={{ margin: 0, paddingLeft: '1.1rem' }}>
              {problems.map((problem) => (
                <li key={problem}>{problem}</li>
              ))}
            </ul>
          </Alert>
        )}

        {/* Dit avant l'enregistrement, pas après : c'est une écriture sur
            plusieurs lignes, et la seule façon de la défaire est de la refaire
            autrement. */}
        {batch && (
          <span className="subtle">
            Les causes choisies remplaceront celles des {count} lignes sélectionnées,
            y compris celles qui en portent déjà.
          </span>
        )}
      </div>
    </Modal>
  )
}
