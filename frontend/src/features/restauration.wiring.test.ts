/**
 * Les points de restauration sont atteignables.
 *
 * Contrôle de câblage : l'écran existe et se teste seul, encore faut-il qu'un
 * onglet y mène et que le client parle aux bonnes routes.
 */

import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const read = (path: string) =>
  readFileSync(new URL(path, import.meta.url), 'utf8').replace(/\r\n/g, '\n')

const AUDIT = read('./Audit.tsx')
const API = read('../lib/api.ts')
const FORMAT = read('../lib/format.ts')
const UI = read('../components/ui.tsx')

describe('Les points de restauration', () => {
  it('ont leur onglet dans le journal d’audit', () => {
    expect(AUDIT).toContain("{ id: 'restore', label: 'Points de restauration' }")
    expect(AUDIT).toContain("{tab === 'restore' && <RestorePoints overview={overview} />}")
  })

  it('le client parle aux routes du serveur', () => {
    expect(API).toContain('`/campaigns/${id}/snapshots`')
    expect(API).toContain('`/campaigns/${id}/snapshots/${snapshotId}/restore`')
  })

  it('un retour en arrière a son libellé dans le journal d’audit', () => {
    expect(FORMAT).toContain("RESTORE: 'Retour en arrière'")
    expect(AUDIT).toContain("RESTORE: 'danger'")
  })

  it('une suppression dit où aller pour revenir en arrière', () => {
    expect(UI).toContain('Se défait par un point de restauration')
    expect(UI).not.toContain('Sans retour depuis l’application')
  })
})
