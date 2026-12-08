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

/**
 * Le journal GENERIQUE importé prime sur la consolidation.
 *
 * Le serveur lit désormais les quantités importées dès que le journal en
 * porte. L'écran de consolidation, lui, continue de montrer ce que donnent les
 * feuilles : sans un mot, il afficherait des chiffres que les écarts ne
 * retiennent plus, et son bouton principal remplacerait un import sans le dire.
 */
describe('Le journal importé prime, et l’écran de consolidation le dit', () => {
  const API = read('../lib/api.ts')

  it('l’aperçu reçoit l’information du serveur', () => {
    expect(API).toMatch(/importPrevails\?: boolean[\s\S]*consolidation\/preview/)
    expect(SCREEN).toContain('preview.data?.importPrevails === true')
  })

  it('un bandeau nomme le journal et dit ce qui compte', () => {
    const bandeau = SCREEN.slice(
      SCREEN.indexOf('{importPrevails && ('),
      SCREEN.indexOf('{confirmReplace && ('),
    )
    expect(bandeau).toContain('porte les quantités importées de l’ERP')
    expect(bandeau).toContain('${genericName}')
    expect(bandeau).toContain('l’import prime sur la')
    expect(bandeau).toContain('un nouvel import les met à jour')
  })

  it('le nom du journal vient de la campagne, pas d’une constante', () => {
    expect(SCREEN).toContain(
      '`${overview.campaign.config.generic_warehouse} / ${overview.campaign.config.generic_location}`',
    )
  })

  it('consolider demande alors confirmation au lieu d’écrire', () => {
    expect(SCREEN).toContain(
      'onClick={() => (importPrevails ? setConfirmReplace(true) : run.mutate())}',
    )
  })

  it('la confirmation dit ce qui est remplacé et comment le défaire', () => {
    const fenetre = SCREEN.slice(
      SCREEN.indexOf('{confirmReplace && ('),
      SCREEN.indexOf('{orphanRows.length > 0 && ('),
    )
    expect(fenetre).toContain('Remplacer les quantités importées de l’ERP ?')
    expect(fenetre).toContain('Remplacer par la consolidation')
    expect(fenetre).toContain('onClick={() => run.mutate()}')
    expect(fenetre).toContain('jusqu’au prochain import')
    expect(fenetre).toContain('point de restauration')
    expect(fenetre).toContain('Annuler')
  })

  it('la fenêtre se ferme une fois la consolidation faite', () => {
    const succes = SCREEN.slice(
      SCREEN.indexOf('const run = useMutation({'),
      SCREEN.indexOf('const reclassify = useMutation({'),
    )
    expect(succes).toContain('setConfirmReplace(false)')
  })

  it('le message de succès dit qu’un import a été remplacé', () => {
    expect(API).toContain('replacedImport?: boolean')
    expect(SCREEN).toMatch(/result\.replacedImport\s*\?[\s\S]*sont remplacées/)
  })
})
