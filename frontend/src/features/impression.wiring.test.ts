/**
 * L'impression d'une sélection lit les modes **de la sélection**.
 *
 * Contrôle de câblage : `batchPrintModes` est juste, encore faut-il que l'écran
 * des feuilles le calcule sur les zones cochées. Il le calculait sur le site
 * entier, et une zone cochée seule se voyait offrir un document que le serveur
 * lui refusait.
 */

import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const read = (path: string) =>
  readFileSync(new URL(path, import.meta.url), 'utf8').replace(/\r\n/g, '\n')

const SHEETS = read('./preparation.sheets.tsx')
const ZONES = read('./generic.zones.tsx')

describe('Les deux écrans d’impression groupée', () => {
  it('passent par le même calcul', () => {
    for (const source of [SHEETS, ZONES]) {
      expect(source).toContain('batchPrintModes(')
      expect(source).not.toMatch(/for \(const mode of zone\.printModes/)
    }
  })

  it('la sélection est calculée sur les zones cochées', () => {
    expect(SHEETS).toMatch(/batchPrintModes\(\(zones\.data \?\? \[\]\)\.filter\(\(zone\) => wanted\.has\(zone\.id\)\)\)/)
    expect(SHEETS).toContain('const printed = selectionBatch ?? batch')
    expect(SHEETS).toContain('modes={printed.modes}')
    expect(SHEETS).not.toContain('modes={batch.modes}')
  })
})
