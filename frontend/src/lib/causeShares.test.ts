/**
 * Les causes d'un écart, côté écran : ce qu'on accepte, et ce qui part.
 *
 * Un écart porte jusqu'à trois causes, chacune avec son commentaire et, si on
 * sait la chiffrer, sa part. Ces contrôles fixent les règles que la fenêtre
 * applique avant d'envoyer — les mêmes que le serveur — et les deux endroits où
 * une cause pouvait se perdre sans bruit : changer la principale depuis la
 * grille, et enregistrer une ligne par la route du lot.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

const saveVarianceAnalysis = vi.fn(() => Promise.resolve({}))
const saveVarianceCauses = vi.fn(() => Promise.resolve({ updated: 3 }))

vi.mock('./api', () => ({
  api: {
    saveVarianceAnalysis: (...args: unknown[]) => saveVarianceAnalysis(...(args as [])),
    saveVarianceCauses: (...args: unknown[]) => saveVarianceCauses(...(args as [])),
  },
}))

const {
  MAX_CAUSES, causeProblems, causesSummary, fromDrafts, saveCauses, toDrafts, withPrincipal,
} = await import('./causeShares')

const draft = (causeCode: string, sharePct = '', comment = '') => ({ causeCode, sharePct, comment })

beforeEach(() => {
  saveVarianceAnalysis.mockClear()
  saveVarianceCauses.mockClear()
})

describe('Ce qu’on accepte', () => {
  it('trois causes au plus', () => {
    expect(MAX_CAUSES).toBe(3)
  })

  it('une cause seule, sans part, ne pose aucun problème', () => {
    expect(causeProblems([draft('3')])).toEqual([])
  })

  it('des parts qui ne totalisent pas cent sont acceptées', () => {
    // Exiger le total obligerait à inventer un chiffre pour ce qu'on n'a pas
    // encore compris.
    expect(causeProblems([draft('3', '60'), draft('7', '25')])).toEqual([])
  })

  it('la même cause deux fois est refusée', () => {
    expect(causeProblems([draft('3'), draft('3')])).toHaveLength(1)
  })

  it('des parts au-delà de cent sont refusées', () => {
    expect(causeProblems([draft('3', '70'), draft('7', '40')]).join(' ')).toMatch(/110/)
  })

  it('trois tiers font cent, malgré la virgule flottante', () => {
    expect(causeProblems([draft('1', '33,3'), draft('2', '33,3'), draft('3', '33,4')])).toEqual([])
  })

  it.each(['0', '-5', '101', 'abc'])('une part de « %s » est refusée', (texte) => {
    expect(causeProblems([draft('3', texte)])).toHaveLength(1)
  })

  it('une part sur une ligne sans cause serait perdue : elle est signalée', () => {
    expect(causeProblems([draft('', '40')])).toHaveLength(1)
  })

  it('le commentaire de la première ligne vit sans cause', () => {
    // On peut noter ce qu'on a constaté avant de savoir à quoi l'attribuer.
    expect(causeProblems([draft('', '', 'palette introuvable')])).toEqual([])
  })

  it('mais pas celui d’une ligne suivante', () => {
    expect(causeProblems([draft('3'), draft('', '', 'et aussi…')])).toHaveLength(1)
  })

  it('tous les problèmes sont dits d’un coup', () => {
    expect(causeProblems([draft('3', '150'), draft('3', '')]).length).toBeGreaterThanOrEqual(2)
  })
})

describe('Ce qui part', () => {
  it('les lignes sans cause ne partent pas', () => {
    expect(fromDrafts([draft('3', '60', ' transfert '), draft('')])).toEqual([
      { causeCode: '3', comment: 'transfert', sharePct: 60 },
    ])
  })

  it('une part vide est « non chiffrée », pas zéro', () => {
    expect(fromDrafts([draft('3')])[0]!.sharePct).toBeNull()
  })

  it('la virgule française est comprise', () => {
    expect(fromDrafts([draft('3', '33,5')])[0]!.sharePct).toBe(33.5)
  })

  it('un écart sans cause s’ouvre sur une ligne vide', () => {
    expect(toDrafts([])).toEqual([draft('')])
    expect(toDrafts(undefined)).toHaveLength(1)
  })

  it('l’aller-retour rend ce qu’il a reçu', () => {
    const causes = [
      { causeCode: '3', comment: 'transfert', sharePct: 60 },
      { causeCode: '7', comment: '', sharePct: null },
    ]
    expect(fromDrafts(toDrafts(causes))).toEqual(causes)
  })
})

describe('Changer la cause principale depuis la grille', () => {
  const trois = [
    { causeCode: '3', comment: 'transfert', sharePct: 60 },
    { causeCode: '7', comment: 'rebut', sharePct: 30 },
    { causeCode: '5', comment: '', sharePct: null },
  ]

  it('garde les autres causes', () => {
    // Le défaut évité : envoyer « une cause, un commentaire » effaçait les
    // deux autres sans rien dire.
    expect(withPrincipal(trois, '1', 'transfert')).toEqual([
      { causeCode: '1', comment: 'transfert', sharePct: 60 },
      trois[1],
      trois[2],
    ])
  })

  it('ne fait pas apparaître deux fois la même cause', () => {
    expect(withPrincipal(trois, '7', 'x').map((c) => c.causeCode)).toEqual(['7', '5'])
  })

  it('retirer la principale retire toutes les causes', () => {
    expect(withPrincipal(trois, null, 'x')).toEqual([])
  })

  it('poser une cause sur un écart qui n’en a pas', () => {
    expect(withPrincipal(undefined, '3', 'vu')).toEqual([
      { causeCode: '3', comment: 'vu', sharePct: null },
    ])
  })
})

describe('Les causes sur une ligne', () => {
  const referentiel = [
    { code: '3', label: 'Écarts expéditions' },
    { code: '7', label: 'Rebuts non déclarés' },
  ] as never

  it('le libellé de la première, le code des suivantes, les parts', () => {
    expect(
      causesSummary(
        [
          { causeCode: '3', comment: '', sharePct: 60 },
          { causeCode: '7', comment: '', sharePct: null },
        ],
        referentiel,
      ),
    ).toBe('3 — Écarts expéditions (60 %) · 7')
  })

  it('rien pour un écart sans cause', () => {
    expect(causesSummary([], referentiel)).toBe('')
    expect(causesSummary(undefined)).toBe('')
  })
})

describe('L’envoi', () => {
  const causes = [{ causeCode: '3', comment: '', sharePct: null }]

  it('une ligne est écrite telle qu’elle est à l’écran', async () => {
    // Par la route d'une ligne : un commentaire vidé y est effacé. Par celle du
    // lot, il aurait été gardé — et vider le champ n'effaçait donc rien.
    await saveCauses('c1', ['P-1'], causes, '')

    expect(saveVarianceAnalysis).toHaveBeenCalledWith('c1', 'P-1', {
      causes, comment: '', accepted: true,
    })
    expect(saveVarianceCauses).not.toHaveBeenCalled()
  })

  it('sans cause, la ligne n’est pas marquée traitée', async () => {
    await saveCauses('c1', ['P-1'], [], 'vu')
    expect(saveVarianceAnalysis).toHaveBeenCalledWith('c1', 'P-1', {
      causes: [], comment: 'vu', accepted: false,
    })
  })

  it('un lot part en un seul appel', async () => {
    const rendu = await saveCauses('c1', ['P-1', 'P-2', 'P-3'], causes, '')

    expect(saveVarianceCauses).toHaveBeenCalledTimes(1)
    expect(saveVarianceCauses).toHaveBeenCalledWith('c1', {
      itemNumbers: ['P-1', 'P-2', 'P-3'], causes, comment: '',
    })
    expect(saveVarianceAnalysis).not.toHaveBeenCalled()
    expect(rendu.updated).toBe(3)
  })
})
