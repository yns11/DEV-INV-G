/**
 * The print dialog, shared by the two screens that need it.
 *
 * Printing happens *before* counting: the sheets are prepared, handed out, and
 * only then filled in. It therefore belongs to the preparation screen as much
 * as to the counting one — and having one dialog rather than two is what keeps
 * the print matrix (which document is offered when) from drifting between them.
 */

import { useState } from 'react'

import { downloads } from '../lib/api'
import { PRINT_MODE_LABELS, type PrintMode, type Zone } from '../lib/types'
import {
  Alert, Badge, Button, Field, Icons, Modal, Switch, useDownload,
} from './ui'

/**
 * Ce qu'un lot de zones peut produire à l'impression, et combien de feuilles
 * chaque document donnerait.
 *
 * Calculé sur **les zones imprimées** — toutes, ou la sélection — et jamais sur
 * le site entier quand on n'imprime que la sélection : proposer « sans
 * quantités » parce qu'une autre zone en a une liste, à une sélection qui n'en
 * a aucune, c'est offrir un choix que le serveur refusera.
 *
 * Quand le lot mélange des zones à liste et des zones en saisie libre sans
 * liste, « toutes les feuilles à compter » vient en tête : c'est la pile de la
 * veille d'inventaire, d'un seul tenant, chaque zone dans sa forme.
 */
export function batchPrintModes(zones: Pick<Zone, 'printModes'>[]): {
  modes: PrintMode[]
  counts: Record<PrintMode, number>
} {
  const counts: Record<PrintMode, number> = { counter: 0, blank: 0, list: 0, filled: 0 }
  let blankOnly = 0
  for (const zone of zones) {
    const modes = zone.printModes ?? []
    for (const mode of modes) counts[mode] = (counts[mode] ?? 0) + 1
    if (modes.includes('list') || modes.includes('blank')) counts.counter += 1
    if (modes.includes('blank') && !modes.includes('list')) blankOnly += 1
  }
  const mixed = counts.list > 0 && blankOnly > 0
  const modes = (['counter', 'list', 'blank', 'filled'] as PrintMode[]).filter(
    (m) => (m === 'counter' ? mixed : counts[m] > 0),
  )
  return { modes, counts }
}

/**
 * Printing a counting sheet.
 *
 * A sheet is three different documents and only some of them exist at any given
 * moment: a zone with a pre-printed list has nothing to gain from a blank grid,
 * a free-entry zone has no list to print, and the record with quantities does
 * not exist before anything has been counted. Which modes apply is decided
 * server-side and arrives as `zone.printModes`; this dialog offers exactly
 * those, so a choice on screen is never one the endpoint will refuse.
 */
export function PrintModal({
  campaignId,
  sheetId,
  zoneIds,
  modes,
  zonesByMode,
  onClose,
}: {
  campaignId: string
  sheetId?: string
  /**
   * Restrict the batch to these zones.
   *
   * Reprinting one sector, or the four zones whose stack got soaked, is the
   * common case the day after — and printing the whole site again to get them
   * is how a second, contradictory pile of paper ends up on the floor.
   */
  zoneIds?: string[]
  modes: PrintMode[]
  /** For the batch print: how many zones each mode would produce a sheet for. */
  zonesByMode?: Record<PrintMode, number>
  onClose: () => void
}) {
  const startDownload = useDownload()
  const [passNo, setPassNo] = useState<1 | 2>(1)
  const [mode, setMode] = useState<PrintMode>(modes[0] ?? 'list')
  const [withSources, setWithSources] = useState(false)
  const [blankLines, setBlankLines] = useState('40')

  // Une pile « tout » contient aussi des grilles vierges : leur nombre de
  // lignes se règle ici comme pour une impression vierge.
  const asksLines = mode === 'blank' || mode === 'counter'
  const lines = Number(blankLines)
  const linesInvalid =
    asksLines && (!Number.isInteger(lines) || lines < 10 || lines > 180)

  const print = () => {
    const options = {
      mode,
      withSources: mode === 'filled' && withSources,
      blankLines: asksLines ? lines : undefined,
    }
    startDownload(
      sheetId
        ? downloads.countingSheet(campaignId, sheetId, options)
        : downloads.allCountingSheets(campaignId, passNo, {
            ...options,
            zoneIds: zoneIds?.length ? zoneIds.join(',') : undefined,
          }),
    )
    onClose()
  }

  if (modes.length === 0) {
    return (
      <Modal
        title="Impression"
        onClose={onClose}
        width={520}
        footer={<Button onClick={onClose}>Fermer</Button>}
      >
        <Alert tone="info" title="Rien à imprimer pour l’instant">
          Aucune zone n’a de liste d’articles ni de saisie libre déclarée.
        </Alert>
      </Modal>
    )
  }

  return (
    <Modal
      title={
        sheetId
          ? 'Imprimer cette feuille'
          : zoneIds?.length
            ? `Imprimer ${zoneIds.length} zone(s)`
            : 'Imprimer les feuilles'
      }
      onClose={onClose}
      width={600}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Annuler
          </Button>
          <Button
            variant="primary"
            icon={<Icons.printer size={14} />}
            disabled={linesInvalid}
            onClick={print}
          >
            Imprimer
          </Button>
        </>
      }
    >
      <div className="stack">
        {!sheetId && (
          <Field label="Comptage">
            <div className="segmented">
              {([1, 2] as const).map((value) => (
                <button
                  key={value}
                  className={`segmented__item${passNo === value ? ' segmented__item--active' : ''}`}
                  onClick={() => setPassNo(value)}
                >
                  Comptage n°{value}
                </button>
              ))}
            </div>
          </Field>
        )}

        <Field label="Document">
          <div className="chips">
            {modes.map((value) => (
              <button
                key={value}
                className={`chip${mode === value ? ' chip--active' : ''}`}
                onClick={() => setMode(value)}
              >
                {PRINT_MODE_LABELS[value]}
                {zonesByMode && (
                  <Badge tone="neutral">{zonesByMode[value] ?? 0} zone(s)</Badge>
                )}
              </button>
            ))}
          </div>
        </Field>

        {asksLines && (
          <Field
            label={mode === 'counter' ? 'Nombre de lignes des feuilles vierges' : 'Nombre de lignes'}
            hint={
              mode === 'counter'
                ? 'Entre 10 et 180 — pour les zones en saisie libre qui n’ont pas réglé les leurs.'
                : 'Entre 10 et 180.'
            }
            error={linesInvalid ? 'Entier entre 10 et 180.' : undefined}
          >
            <input
              className="input num"
              inputMode="numeric"
              value={blankLines}
              onChange={(event) => setBlankLines(event.target.value.trim())}
            />
          </Field>
        )}

        {mode === 'filled' && (
          <Switch
            checked={withSources}
            onChange={setWithSources}
            label="Ajouter les colonnes Source et Commentaire"
          />
        )}

        <Alert tone="info" title={PRINT_MODE_LABELS[mode]}>
          {mode === 'blank' && 'Une grille vide : le compteur écrit la référence et la quantité.'}
          {mode === 'counter' && 'Une seule pile, dans l’ordre des zones : la liste à parcourir pour chaque zone qui en a une, une grille vide pour chaque zone en saisie libre qui n’en a pas.'}
          {mode === 'list' && 'La liste à parcourir, plus 4 lignes libres en bord de ligne, 2 en WIP et 2 en WIP terminé.'}
          {mode === 'filled' && 'Toutes les lignes portant une référence, y compris « non compté ». Aucune ligne vide ajoutée.'}
        </Alert>
      </div>
    </Modal>
  )
}
