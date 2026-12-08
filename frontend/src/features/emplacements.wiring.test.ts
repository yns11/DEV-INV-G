/**
 * L'onglet Emplacements : retirer un emplacement du périmètre, y compris en
 * analyse.
 *
 * Le serveur distingue maintenant le **référentiel** des emplacements, gelé à
 * l'entrée en analyse, du **périmètre** — retirer un emplacement — qui reste
 * ouvert. L'écran lisait la première permission pour décider des deux : tant
 * qu'il la lit, la grille n'est plus sélectionnable en analyse, et le droit
 * accordé par le serveur n'est atteignable par aucun bouton.
 *
 * Contrôles de câblage : ils lisent le source de l'écran.
 */

import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const read = (path: string) =>
  readFileSync(new URL(path, import.meta.url), 'utf8').replace(/\r\n/g, '\n')

const SCREEN = read('./Counting.tsx')
const TAB = SCREEN.slice(
  SCREEN.indexOf('function LocationsTab('),
  SCREEN.indexOf('function ControlsTab('),
)

describe('L’onglet Emplacements', () => {
  it('lit la permission de périmètre, pas celle du référentiel', () => {
    expect(TAB).toContain('const editable = overview.permissions.locationScope')
    expect(TAB).not.toContain('overview.permissions.locations')
  })

  it('montre les emplacements qu’un journal seul fait exister', () => {
    expect(TAB).toContain("key: 'journalOnly'")
    expect(TAB).toContain('Journal seul')
  })

  it('en analyse, le retrait passe par une confirmation', () => {
    expect(TAB).toMatch(
      /inAnalysis\s*\?\s*setConfirming\(true\)\s*:\s*setStatus\.mutate\(\{ keys: selectedKeys\(\), status: 'DISABLED' \}\)/,
    )
    expect(TAB).toContain('ne peut pas être défait dans cette phase')
  })

  it('en analyse, la réactivation n’est pas proposée', () => {
    expect(TAB).toMatch(/\{!inAnalysis && \(\s*<Button[^>]*>[\s\S]{0,400}?Réactiver/)
  })

  it('annonce que le retrait sort l’emplacement des écarts', () => {
    expect(TAB).toContain('écarts compris')
  })
})
