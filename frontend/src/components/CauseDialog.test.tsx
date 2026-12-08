/**
 * La fenêtre d'affectation : jusqu'à trois causes par écart.
 *
 * Ce qui se vérifie ici :
 *
 * * une ligne s'ouvre sur ce qu'elle porte, un lot à blanc ;
 * * on ajoute des causes jusqu'à trois, pas davantage ;
 * * ce qui part est exactement ce qui est à l'écran — causes, parts,
 *   commentaires — dans l'ordre ;
 * * une saisie incohérente se voit **avant** l'envoi, et bloque le bouton ;
 * * une cause désactivée reste affichée sur l'écart qui la porte.
 */

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { CauseDialog } from './CauseDialog'
import type { AssignableCause, CauseShare } from '../lib/types'

const CAUSES = [
  { code: '3', label: 'Écarts expéditions' },
  { code: '7', label: 'Rebuts non déclarés' },
  { code: '99', label: 'Autre / à qualifier' },
] as AssignableCause[]

function open({
  count = 1,
  initialCauses = [] as CauseShare[],
  initialComment = '',
} = {}) {
  const onSubmit = vi.fn()
  render(
    <CauseDialog
      count={count}
      initialCauses={initialCauses}
      initialComment={initialComment}
      causes={CAUSES}
      title="Cause de l’écart"
      onSubmit={onSubmit}
      onClose={() => {}}
    />,
  )
  return onSubmit
}

const enregistrer = () => screen.getByRole('button', { name: /Enregistrer|Affecter aux/ })

describe('Ce que la fenêtre montre', () => {
  it('une ligne s’ouvre sur ses causes, leurs parts et leurs commentaires', () => {
    open({
      initialCauses: [
        { causeCode: '3', comment: 'transfert non saisi', sharePct: 60 },
        { causeCode: '7', comment: 'rebut du 12', sharePct: null },
      ],
    })
    expect(screen.getByLabelText('Cause n°1')).toHaveValue('3')
    expect(screen.getByLabelText('Part de la cause n°1')).toHaveValue('60')
    expect(screen.getByLabelText('Commentaire de la cause n°1')).toHaveValue('transfert non saisi')
    expect(screen.getByLabelText('Cause n°2')).toHaveValue('7')
    expect(screen.getByLabelText('Part de la cause n°2')).toHaveValue('')
  })

  it('un écart sans cause garde son commentaire sur la première ligne', () => {
    open({ initialComment: 'palette introuvable' })
    expect(screen.getByLabelText('Cause n°1')).toHaveValue('')
    expect(screen.getByLabelText('Commentaire de la cause n°1')).toHaveValue('palette introuvable')
  })

  it('une cause désactivée reste affichée sur l’écart qui la porte', () => {
    // Sinon ouvrir la fenêtre la remplacerait par « non affectée » au premier
    // enregistrement.
    open({ initialCauses: [{ causeCode: '42', comment: '', sharePct: null }] })
    expect(screen.getByLabelText('Cause n°1')).toHaveValue('42')
    expect(screen.getByRole('option', { name: /42 — cause désactivée/ })).toBeTruthy()
  })

  it('un lot dit ce qu’un commentaire vide fera', () => {
    open({ count: 20 })
    expect(screen.getByText(/ne touche pas aux commentaires déjà écrits/)).toBeTruthy()
    expect(screen.getByText(/remplaceront celles des 20 lignes/)).toBeTruthy()
  })
})

describe('Jusqu’à trois causes', () => {
  it('on en ajoute deux, puis le bouton disparaît', async () => {
    open()
    const ajouter = () => screen.queryByRole('button', { name: 'Ajouter une cause' })
    await userEvent.click(ajouter()!)
    await userEvent.click(ajouter()!)

    expect(screen.getByLabelText('Cause n°3')).toBeTruthy()
    expect(ajouter()).toBeNull()
  })

  it('on en retire une', async () => {
    open({
      initialCauses: [
        { causeCode: '3', comment: '', sharePct: null },
        { causeCode: '7', comment: '', sharePct: null },
      ],
    })
    await userEvent.click(screen.getByRole('button', { name: 'Retirer la cause n°1' }))

    expect(screen.getByLabelText('Cause n°1')).toHaveValue('7')
    expect(screen.queryByLabelText('Cause n°2')).toBeNull()
  })
})

describe('Ce qui part', () => {
  it('les causes dans l’ordre, avec leurs parts et leurs commentaires', async () => {
    const onSubmit = open()
    await userEvent.selectOptions(screen.getByLabelText('Cause n°1'), '3')
    await userEvent.type(screen.getByLabelText('Part de la cause n°1'), '60')
    await userEvent.type(screen.getByLabelText('Commentaire de la cause n°1'), 'transfert')
    await userEvent.click(screen.getByRole('button', { name: 'Ajouter une cause' }))
    await userEvent.selectOptions(screen.getByLabelText('Cause n°2'), '7')
    await userEvent.click(enregistrer())

    expect(onSubmit).toHaveBeenCalledWith(
      [
        { causeCode: '3', comment: 'transfert', sharePct: 60 },
        { causeCode: '7', comment: '', sharePct: null },
      ],
      'transfert',
    )
  })

  it('sans cause, le commentaire part quand même', async () => {
    const onSubmit = open()
    await userEvent.type(screen.getByLabelText('Commentaire de la cause n°1'), 'à recompter')
    await userEvent.click(enregistrer())

    expect(onSubmit).toHaveBeenCalledWith([], 'à recompter')
  })

  it('vider une cause la retire de l’envoi', async () => {
    const onSubmit = open({ initialCauses: [{ causeCode: '3', comment: 'x', sharePct: null }] })
    await userEvent.selectOptions(screen.getByLabelText('Cause n°1'), '')
    await userEvent.click(enregistrer())

    expect(onSubmit).toHaveBeenCalledWith([], 'x')
  })
})

describe('Une saisie incohérente se voit avant l’envoi', () => {
  it('la même cause deux fois bloque le bouton et dit pourquoi', async () => {
    const onSubmit = open({ initialCauses: [{ causeCode: '3', comment: '', sharePct: null }] })
    await userEvent.click(screen.getByRole('button', { name: 'Ajouter une cause' }))
    await userEvent.selectOptions(screen.getByLabelText('Cause n°2'), '3')

    expect(enregistrer()).toBeDisabled()
    expect(within(screen.getByRole('alert')).getByText(/déjà retenue/)).toBeTruthy()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('des parts au-delà de cent aussi', async () => {
    open({
      initialCauses: [
        { causeCode: '3', comment: '', sharePct: 70 },
        { causeCode: '7', comment: '', sharePct: null },
      ],
    })
    await userEvent.type(screen.getByLabelText('Part de la cause n°2'), '40')

    expect(enregistrer()).toBeDisabled()
    expect(screen.getByText(/ne peuvent pas dépasser 100/)).toBeTruthy()
  })

  it('corrigée, elle se débloque', async () => {
    open({ initialCauses: [{ causeCode: '3', comment: '', sharePct: null }] })
    await userEvent.type(screen.getByLabelText('Part de la cause n°1'), '150')
    expect(enregistrer()).toBeDisabled()

    await userEvent.clear(screen.getByLabelText('Part de la cause n°1'))
    await userEvent.type(screen.getByLabelText('Part de la cause n°1'), '50')
    expect(enregistrer()).toBeEnabled()
  })
})
