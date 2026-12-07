/**
 * Supprimer les journaux de comptage sélectionnés — le câblage de l'écran.
 *
 * Le serveur sait supprimer ; encore faut-il qu'un bouton l'atteigne, et qu'il
 * ne l'atteigne pas d'un seul clic : les lignes comptées partent avec le
 * journal.
 */

import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const read = (path: string) =>
  readFileSync(new URL(path, import.meta.url), 'utf8').replace(/\r\n/g, '\n')

const SCREEN = read('./Counting.tsx')
const API = read('../lib/api.ts')
const TAB = SCREEN.slice(0, SCREEN.indexOf('function LocationsTab('))

describe('La suppression de journaux', () => {
  it('a sa route côté client', () => {
    expect(API).toContain('deleteJournals:')
    expect(API).toContain('/counting/journals/delete')
  })

  it('le bouton ouvre une confirmation, il ne supprime pas', () => {
    expect(TAB).toMatch(/onClick=\{\(\) => setDeleting\(true\)\}[\s\S]{0,200}Supprimer/)
    expect(TAB).toContain('{deleting && (')
    expect(TAB).toContain('<ConfirmDelete')
  })

  it('la confirmation envoie la sélection', () => {
    expect(TAB).toContain('onConfirm={() => removeJournals.mutate([...selected])}')
    expect(TAB).toContain('api.deleteJournals(campaignId, ids)')
  })

  it('dit ce qui part et ce qui reste', () => {
    expect(TAB).toContain('Leurs lignes comptées')
    expect(TAB).toContain('Les emplacements restent dans le périmètre')
  })

  it('n’est offert que là où les journaux sont modifiables', () => {
    expect(TAB).toContain('{selected.size > 0 && editable && (')
  })
})
