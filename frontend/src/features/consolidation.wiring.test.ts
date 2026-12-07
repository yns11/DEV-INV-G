/**
 * Un WIP sans nomenclature se voit, et ne bloque plus.
 *
 * Le serveur a rétrogradé ce constat de « bloquant » à « avertissement ». Ce
 * qui le rendait visible était précisément le blocage : la liste rouge des
 * points bloquants. Sans relais à l'écran, la quantité écartée du journal ne
 * serait plus annoncée nulle part avant de consolider — soit le silence que le
 * blocage existait pour empêcher.
 *
 * Contrôles de câblage : ils lisent le source de l'écran.
 */

import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

// Le chemin passe par une variable : écrit en littéral dans `new URL(…)`, le
// bundler le prend pour une ressource à servir et rend une URL qui n'est plus
// un fichier.
const read = (path: string) =>
  readFileSync(new URL(path, import.meta.url), 'utf8').replace(/\r\n/g, '\n')

const SCREEN = read('./generic.consolidation.tsx')

/** Le tableau des pilules, isolé du reste du fichier. */
const PILLS = SCREEN.slice(
  SCREEN.indexOf('const EXCEPTION_PILLS'),
  SCREEN.indexOf('// Consolidation'),
)

describe('Le WIP sans nomenclature à l’écran de consolidation', () => {
  it('a sa pilule parmi les signalements', () => {
    expect(PILLS).toContain("code: 'WIP_WITHOUT_BOM'")
    expect(PILLS).toContain("label: 'WIP sans nomenclature'")
  })

  it('elle vient en tête : c’est elle qui s’ouvre par défaut', () => {
    const codes = [...PILLS.matchAll(/code: '([A-Z_]+)'/g)].map((m) => m[1])
    expect(codes[0]).toBe('WIP_WITHOUT_BOM')
    expect(SCREEN).toContain('useState(EXCEPTION_PILLS[0]!.code)')
  })

  it('dit que la quantité est écartée, et comment la faire entrer', () => {
    expect(PILLS).toMatch(/écartée du journal/)
    expect(PILLS).toMatch(/WIP assemblé/)
  })

  it('le bandeau des lignes concernées n’est plus une alerte bloquante', () => {
    const bandeau = SCREEN.slice(
      SCREEN.indexOf('{orphanRows.length > 0 && ('),
      SCREEN.indexOf('Compter ces assemblages tels quels'),
    )
    expect(bandeau).toContain('tone="warning"')
    expect(bandeau).not.toContain('tone="danger"')
    expect(SCREEN).toContain('La consolidation n’est pas bloquée.')
  })

  it('le bouton de reclassement reste proposé', () => {
    expect(SCREEN).toContain('Compter ces assemblages tels quels')
    expect(SCREEN).toContain("api.reclassifyWip(campaignId, lineIds, 'WIP_OK')")
  })

  it('seuls les points bloquants du serveur désactivent la consolidation', () => {
    expect(SCREEN).toContain("f.severity === 'BLOCKER'")
    expect(SCREEN).toMatch(/disabled=\{[^}]*blocking\.length > 0\}/)
    expect(SCREEN).not.toMatch(/disabled=\{[^}]*orphanRows/)
  })
})
