/**
 * Les points de restauration à l'écran : ce qu'on y lit, et le retour.
 *
 * Revenir à un point est le geste le plus lourd de l'application — la campagne
 * entière, phase comprise. Ce qui se vérifie ici :
 *
 * * chaque point dit **ce qu'il précède**, sa phase et d'où il vient ;
 * * le retour ne part **jamais** d'un seul clic : il passe par une confirmation
 *   qui dit ce qui revient, et qu'il se défait ;
 * * il n'est offert qu'au propriétaire ;
 * * poser un point à la main envoie son libellé.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { RestorePoints } from './audit.snapshots'
import { ToastProvider } from '../components/ui'
import type { Overview, Snapshot } from '../lib/types'

const POINTS: Snapshot[] = [
  {
    id: 'p2',
    createdAt: '2026-12-07T10:00:00+00:00',
    createdBy: 'chef@usine.fr',
    kind: 'AUTO',
    reason: 'Avant : changer le statut de la campagne',
    campaignStatus: 'COUNTING',
    rowCount: 1234,
  },
  {
    id: 'p1',
    createdAt: '2026-12-07T09:00:00+00:00',
    createdBy: 'chef@usine.fr',
    kind: 'MANUAL',
    reason: 'Avant de charger les journaux',
    campaignStatus: 'COUNTING',
    rowCount: 900,
  },
]

const restoreSnapshot = vi.fn(() =>
  Promise.resolve({ snapshotId: 'p2', undoSnapshotId: 'u1', status: 'COUNTING', rows: 1234 }),
)
const createSnapshot = vi.fn(() => Promise.resolve(POINTS[1]))

vi.mock('../lib/api', () => ({
  api: {
    snapshots: () => Promise.resolve(POINTS),
    restoreSnapshot: (...args: unknown[]) => restoreSnapshot(...(args as [])),
    createSnapshot: (...args: unknown[]) => createSnapshot(...(args as [])),
  },
}))

function overview({
  isOwner = true,
  canWrite = true,
  status = 'ANALYSIS',
}: { isOwner?: boolean; canWrite?: boolean; status?: string } = {}): Overview {
  return {
    campaign: { id: 'c1', code: 'INV-1', status },
    access: { role: isOwner ? 'OWNER' : 'READER', canWrite, isOwner, owner: 'chef@usine.fr' },
  } as unknown as Overview
}

function show(over: Parameters<typeof overview>[0] = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <RestorePoints overview={overview(over)} />
      </ToastProvider>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  restoreSnapshot.mockClear()
  createSnapshot.mockClear()
})

describe('La liste des points', () => {
  it('dit ce que chaque point précède', async () => {
    show()
    expect(await screen.findByText('Avant : changer le statut de la campagne')).toBeTruthy()
    expect(screen.getByText('Avant de charger les journaux')).toBeTruthy()
  })

  it('dit d’où il vient', async () => {
    show()
    await screen.findByText('Avant : changer le statut de la campagne')
    expect(screen.getByText('Automatique')).toBeTruthy()
    expect(screen.getByText('Posé à la main')).toBeTruthy()
  })

  it('annonce que la phase revient avec le reste', async () => {
    show()
    expect(await screen.findByText(/phase comprise/)).toBeTruthy()
  })
})

describe('Revenir à un point', () => {
  it('ne part pas d’un seul clic', async () => {
    show()
    const [premier] = await screen.findAllByRole('button', { name: 'Revenir à cet état' })
    await userEvent.click(premier!)

    expect(restoreSnapshot).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toBeTruthy()
  })

  it('la confirmation dit ce qui revient, et que cela se défait', async () => {
    show()
    const [premier] = await screen.findAllByRole('button', { name: 'Revenir à cet état' })
    await userEvent.click(premier!)

    const dialogue = within(screen.getByRole('dialog'))
    expect(dialogue.getByText('Toute la campagne revient à cet état')).toBeTruthy()
    expect(dialogue.getByText(/Tout ce qui a été fait depuis ce point est défait/)).toBeTruthy()
    expect(dialogue.getByText('Ce retour se défait')).toBeTruthy()
  })

  it('confirmé, il envoie le point choisi', async () => {
    show()
    const [premier] = await screen.findAllByRole('button', { name: 'Revenir à cet état' })
    await userEvent.click(premier!)
    await userEvent.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Revenir à cet état' }),
    )

    expect(restoreSnapshot).toHaveBeenCalledWith('c1', 'p2')
  })

  it('annulé, il n’envoie rien', async () => {
    show()
    const [premier] = await screen.findAllByRole('button', { name: 'Revenir à cet état' })
    await userEvent.click(premier!)
    await userEvent.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Annuler' }),
    )

    expect(restoreSnapshot).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('n’est pas offert à qui n’est pas propriétaire', async () => {
    show({ isOwner: false })
    await screen.findByText('Avant : changer le statut de la campagne')

    expect(screen.queryByRole('button', { name: 'Revenir à cet état' })).toBeNull()
    expect(screen.getByText(/réservé à chef@usine.fr/)).toBeTruthy()
  })
})

describe('Poser un point à la main', () => {
  it('envoie le libellé saisi', async () => {
    show()
    await userEvent.type(
      screen.getByLabelText('Libellé du point de restauration'),
      'Avant de tout recharger',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Poser un point maintenant' }))

    expect(createSnapshot).toHaveBeenCalledWith('c1', 'Avant de tout recharger')
  })

  it('n’est pas offert à un lecteur', async () => {
    show({ isOwner: false, canWrite: false })
    await screen.findByText('Avant : changer le statut de la campagne')
    expect(screen.queryByRole('button', { name: 'Poser un point maintenant' })).toBeNull()
  })

  it('ni sur une campagne clôturée', async () => {
    show({ status: 'CLOSED' })
    await screen.findByText('Avant : changer le statut de la campagne')
    expect(screen.queryByRole('button', { name: 'Poser un point maintenant' })).toBeNull()
  })
})
