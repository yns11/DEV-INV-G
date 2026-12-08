/**
 * Ce que la fenêtre d'impression propose, et ce qu'elle envoie.
 *
 * Deux défauts réels à l'origine de ces contrôles :
 *
 * - l'impression d'une **sélection** proposait les documents du site entier :
 *   une zone en saisie libre cochée seule se voyait offrir « sans quantités »
 *   parce qu'une autre zone avait une liste, et le serveur refusait ;
 * - il n'existait aucun moyen d'imprimer **tout** d'un coup : les zones à liste
 *   et les zones vierges partaient en deux piles à réinterclasser à la main.
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { PrintMode } from '../lib/types'

const started: string[] = []
vi.mock('./ui', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./ui')>()),
  useDownload: () => (path: string) => started.push(path),
}))

const { PrintModal, batchPrintModes } = await import('./PrintModal')

const zone = (...printModes: PrintMode[]) => ({ printModes })

describe('Les documents proposés pour un lot de zones', () => {
  it('« tout imprimer » vient en tête quand le lot mélange listes et zones vierges', () => {
    const { modes, counts } = batchPrintModes([
      zone('list'),
      zone('list', 'blank'),
      zone('blank'),
    ])
    expect(modes[0]).toBe('counter')
    expect(counts.counter).toBe(3)
  })

  it('n’est pas proposé quand toutes les zones ont une liste : ce serait « sans quantités »', () => {
    expect(batchPrintModes([zone('list'), zone('list')]).modes).toEqual(['list'])
  })

  it('n’est pas proposé quand aucune zone n’a de liste : ce serait « vierge »', () => {
    expect(batchPrintModes([zone('blank'), zone('blank')]).modes).toEqual(['blank'])
  })

  it('une zone en saisie libre qui porte une liste compte comme une liste', () => {
    // La zone RECYCLAGE ATP : elle s'imprime avec sa liste, pas vierge.
    expect(batchPrintModes([zone('list', 'blank'), zone('list')]).modes).toEqual([
      'list',
      'blank',
    ])
  })

  it('ne propose que ce que le lot produit', () => {
    expect(batchPrintModes([zone('blank', 'filled')]).modes).toEqual(['blank', 'filled'])
    expect(batchPrintModes([]).modes).toEqual([])
  })
})

describe('L’impression « tout »', () => {
  beforeEach(() => {
    started.length = 0
  })

  it('demande le nombre de lignes des feuilles vierges et l’envoie', () => {
    render(
      <PrintModal
        campaignId="c1"
        modes={['counter', 'list', 'blank']}
        zonesByMode={{ counter: 3, list: 2, blank: 1, filled: 0 }}
        onClose={() => {}}
      />,
    )
    expect(screen.getByText('Nombre de lignes des feuilles vierges')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /^Imprimer$/ }))

    expect(started).toHaveLength(1)
    expect(started[0]).toContain('mode=counter')
    expect(started[0]).toContain('blankLines=40')
  })

  it('transmet la sélection', () => {
    render(
      <PrintModal
        campaignId="c1"
        zoneIds={['z1', 'z2']}
        modes={['counter', 'list', 'blank']}
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /^Imprimer$/ }))

    expect(started[0]).toMatch(/zoneIds=z1(%2C|,)z2/)
  })
})
