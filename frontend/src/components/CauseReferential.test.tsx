/**
 * La liste des causes d'écart, dans les paramètres.
 *
 * Elle était figée à ses quatorze lignes d'origine. Ce qui se vérifie ici :
 *
 * * on y **ajoute** une cause — code, libellé, famille ;
 * * on y corrige un libellé, et on désactive une cause sans la supprimer ;
 * * elle ne lit **aucune phase** : seul le droit d'écrire compte, clôture
 *   comprise ;
 * * un lecteur la voit sans pouvoir y toucher.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { CauseReferential } from './CauseReferential'
import { ToastProvider } from './ui'
import type { AssignableCause, Overview } from '../lib/types'

const CAUSES = [
  { code: '1', label: 'Écarts réception', family: 'Goods incoming', description: '', display_order: 1, active: true, is_builtin: true },
  { code: '14', label: 'Vol constaté', family: '', description: '', display_order: 14, active: true, is_builtin: false },
  { code: '99', label: 'Autre / à qualifier', family: 'Non significant', description: '', display_order: 99, active: false, is_builtin: true },
] as AssignableCause[]

const createCause = vi.fn((_id: string, body: { code: string }) =>
  Promise.resolve({ ...CAUSES[1], code: body.code }),
)
const updateCause = vi.fn(() => Promise.resolve(CAUSES[0]))

vi.mock('../lib/api', () => ({
  api: {
    allCauses: () => Promise.resolve(CAUSES),
    createCause: (...args: unknown[]) => createCause(...(args as [string, { code: string }])),
    updateCause: (...args: unknown[]) => updateCause(...(args as [])),
  },
}))

function show({ canWrite = true, status = 'ANALYSIS', permissions = {} } = {}) {
  const overview = {
    campaign: { id: 'c1', status },
    access: { role: canWrite ? 'OWNER' : 'READER', canWrite, isOwner: canWrite, owner: 'chef@usine.fr' },
    // Tout est gelé : la liste des causes ne doit en lire aucune.
    permissions: { thresholds: false, analysis: false, settings: false, ...permissions },
  } as unknown as Overview
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <CauseReferential campaignId="c1" overview={overview} />
      </ToastProvider>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  createCause.mockClear()
  updateCause.mockClear()
})

describe('La liste', () => {
  it('montre chaque cause et d’où elle vient', async () => {
    show()
    expect(await screen.findByLabelText('Libellé de la cause 14')).toHaveValue('Vol constaté')
    expect(screen.getAllByText('Standard')).toHaveLength(2)
    expect(screen.getByText('Ajoutée')).toBeTruthy()
  })

  it('dit qu’elle est commune à toutes les campagnes et ouverte à toute phase', async () => {
    show()
    expect(await screen.findByText(/Commune à toutes les campagnes, et modifiable à toute phase/)).toBeTruthy()
  })
})

describe('Ajouter une cause', () => {
  it('envoie le code, le libellé et la famille', async () => {
    show()
    await userEvent.type(await screen.findByLabelText('Code de la nouvelle cause'), ' 15 ')
    await userEvent.type(screen.getByLabelText('Libellé de la nouvelle cause'), 'Erreur d’unité')
    await userEvent.type(screen.getByLabelText('Famille de la nouvelle cause'), 'Saisie')
    await userEvent.click(screen.getByRole('button', { name: 'Ajouter la cause' }))

    await waitFor(() => expect(createCause).toHaveBeenCalledTimes(1))
    expect(createCause).toHaveBeenCalledWith('c1', {
      code: '15', label: 'Erreur d’unité', family: 'Saisie',
    })
  })

  it('n’est pas possible sans code ni libellé', async () => {
    show()
    const bouton = await screen.findByRole('button', { name: 'Ajouter la cause' })
    expect(bouton).toBeDisabled()

    await userEvent.type(screen.getByLabelText('Code de la nouvelle cause'), '15')
    expect(bouton).toBeDisabled()

    await userEvent.type(screen.getByLabelText('Libellé de la nouvelle cause'), 'Erreur d’unité')
    expect(bouton).toBeEnabled()
  })
})

describe('Corriger une cause', () => {
  it('un libellé changé part en sortant du champ', async () => {
    show()
    const champ = await screen.findByLabelText('Libellé de la cause 14')
    await userEvent.clear(champ)
    await userEvent.type(champ, 'Vol ou disparition')
    await userEvent.tab()

    await waitFor(() => expect(updateCause).toHaveBeenCalledTimes(1))
    expect(updateCause).toHaveBeenCalledWith('c1', '14', { label: 'Vol ou disparition' })
  })

  it('un libellé vidé n’est pas enregistré', async () => {
    show()
    const champ = await screen.findByLabelText('Libellé de la cause 14')
    await userEvent.clear(champ)
    await userEvent.tab()

    expect(updateCause).not.toHaveBeenCalled()
    expect(champ).toHaveValue('Vol constaté')
  })

  it('traverser un champ sans y toucher n’écrit rien', async () => {
    show()
    await userEvent.click(await screen.findByLabelText('Libellé de la cause 14'))
    await userEvent.tab()
    expect(updateCause).not.toHaveBeenCalled()
  })

  it('une cause se désactive — elle ne se supprime pas', async () => {
    show()
    await screen.findByLabelText('Libellé de la cause 14')
    const [premier] = screen.getAllByRole('switch')
    await userEvent.click(premier!)

    await waitFor(() => expect(updateCause).toHaveBeenCalledWith('c1', '1', { active: false }))
    expect(screen.queryByRole('button', { name: /Supprimer/ })).toBeNull()
  })
})

describe('Qui peut y toucher', () => {
  it('reste ouverte sur une campagne clôturée', async () => {
    // Aucune phase ne la ferme : ajouter une cause ne change aucun chiffre.
    show({ status: 'CLOSED' })
    expect(await screen.findByRole('button', { name: 'Ajouter la cause' })).toBeTruthy()
    expect(screen.getByLabelText('Libellé de la cause 14')).toBeEnabled()
  })

  it('un lecteur la voit sans pouvoir la modifier', async () => {
    show({ canWrite: false })
    expect(await screen.findByLabelText('Libellé de la cause 14')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Ajouter la cause' })).toBeNull()
  })
})
