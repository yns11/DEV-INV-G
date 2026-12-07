/**
 * Les points de restauration : revenir à un état antérieur de la campagne.
 *
 * L'application n'avait aucun retour en arrière. Elle garde maintenant l'état
 * complet de la campagne **avant chaque étape** — un chargement, quelle qu'en
 * soit la source, un changement de phase, une consolidation, une suppression —
 * et cet écran permet d'y revenir.
 *
 * Trois choses que l'écran doit dire, parce que c'est le geste le plus lourd de
 * l'application :
 *
 *  - un point est pris *avant* l'étape que son libellé nomme : y revenir, c'est
 *    revenir juste avant elle ;
 *  - la **phase** revient avec le reste — c'est le seul moyen de repasser de
 *    l'analyse au comptage ;
 *  - une restauration se défait : un point est pris juste avant.
 */

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { Overview, Snapshot } from '../lib/types'
import {
  CAMPAIGN_STATUS_LABELS,
  dateTime,
  label as toLabel,
  relativeTime,
} from '../lib/format'
import {
  Alert,
  AsyncBoundary,
  Badge,
  Button,
  Card,
  EmptyState,
  Modal,
  Skeleton,
  useErrorToast,
  useToast,
} from '../components/ui'

/** D'où vient un point, tel qu'on le lit dans la liste. */
export const SNAPSHOT_KIND_LABELS: Record<string, string> = {
  AUTO: 'Automatique',
  MANUAL: 'Posé à la main',
  BEFORE_RESTORE: 'Avant un retour en arrière',
}

export function RestorePoints({ overview }: { overview: Overview }) {
  const campaignId = overview.campaign.id
  const queryClient = useQueryClient()
  const toast = useToast()
  const showError = useErrorToast()
  const [label, setLabel] = useState('')
  const [target, setTarget] = useState<Snapshot | null>(null)

  const query = useQuery({
    queryKey: ['snapshots', campaignId],
    queryFn: () => api.snapshots(campaignId),
  })

  const create = useMutation({
    mutationFn: () => api.createSnapshot(campaignId, label),
    onSuccess: () => {
      setLabel('')
      void queryClient.invalidateQueries({ queryKey: ['snapshots', campaignId] })
      toast.success('Point de restauration posé')
    },
    onError: (error) => showError(error, 'Point de restauration non posé'),
  })

  const restore = useMutation({
    mutationFn: (snapshotId: string) => api.restoreSnapshot(campaignId, snapshotId),
    onSuccess: (result) => {
      setTarget(null)
      // Tout ce que l'écran tient de la campagne est périmé : phase, droits,
      // grilles. Une invalidation ciblée en oublierait forcément une.
      void queryClient.invalidateQueries()
      toast.success(
        'Campagne ramenée à ce point',
        `Phase : ${toLabel(CAMPAIGN_STATUS_LABELS, result.status)}. ` +
          'Un point a été pris juste avant : y revenir annule ce retour.',
      )
    },
    onError: (error) => showError(error, 'Retour en arrière impossible'),
  })

  const closed = overview.campaign.status === 'CLOSED'
  const canCreate = overview.access.canWrite && !closed
  const canRestore = overview.access.isOwner

  return (
    <div className="stack">
      <Alert tone="info" title="Revenir à un état antérieur de la campagne">
        L’application garde l’état complet de la campagne <strong>avant chaque
        étape</strong> — un import, un collage, une lecture ERP, un changement de
        phase, une consolidation, une suppression en lot — et au plus toutes les
        cinq minutes pendant les saisies. Revenir à un point remet la campagne
        exactement dans cet état, <strong>phase comprise</strong>. Le journal
        d’audit, lui, n’est jamais ramené en arrière.
      </Alert>

      <Card
        title="Points de restauration"
        message="Du plus récent au plus ancien. Chacun est pris juste avant l’étape que son libellé nomme."
        actions={
          canCreate && (
            <div className="row" style={{ gap: 'var(--space-2)' }}>
              <input
                className="input"
                style={{ width: 260 }}
                placeholder="Libellé (facultatif)"
                aria-label="Libellé du point de restauration"
                maxLength={200}
                value={label}
                onChange={(event) => setLabel(event.target.value)}
              />
              <Button
                variant="primary"
                disabled={create.isPending}
                onClick={() => create.mutate()}
              >
                {create.isPending ? 'Enregistrement…' : 'Poser un point maintenant'}
              </Button>
            </div>
          )
        }
        flush
      >
        <AsyncBoundary
          query={query}
          skeleton={<Skeleton count={6} height={20} />}
          isEmpty={(rows) => rows.length === 0}
          empty={
            <EmptyState title="Aucun point de restauration pour l’instant">
              Le premier sera pris avant la prochaine étape — ou posez-en un
              maintenant.
            </EmptyState>
          }
        >
          {(rows) => (
            <div className="table-wrap" style={{ maxHeight: 560 }}>
              <table className="data">
                <thead>
                  <tr>
                    <th style={{ width: 190 }}>Pris le</th>
                    <th>État gardé</th>
                    <th style={{ width: 150 }}>Phase</th>
                    <th style={{ width: 190 }}>Origine</th>
                    <th className="num" style={{ width: 110 }}>Lignes</th>
                    <th style={{ width: 210 }}>Par</th>
                    <th style={{ width: 170 }} />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.id}>
                      <td>
                        <div className="num">{dateTime(row.createdAt)}</div>
                        <div className="subtle">{relativeTime(row.createdAt)}</div>
                      </td>
                      <td>{row.reason}</td>
                      <td>
                        <Badge tone="neutral">
                          {toLabel(CAMPAIGN_STATUS_LABELS, row.campaignStatus)}
                        </Badge>
                      </td>
                      <td>
                        <Badge tone={row.kind === 'MANUAL' ? 'accent' : 'neutral'}>
                          {toLabel(SNAPSHOT_KIND_LABELS, row.kind)}
                        </Badge>
                      </td>
                      <td className="num">{row.rowCount.toLocaleString('fr-FR')}</td>
                      <td>{row.createdBy}</td>
                      <td>
                        {canRestore && (
                          <Button size="sm" onClick={() => setTarget(row)}>
                            Revenir à cet état
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </AsyncBoundary>
      </Card>

      {!canRestore && (
        <p className="subtle">
          Revenir à un point est réservé à {overview.access.owner || 'la personne'} qui a
          créé la campagne, et aux administrateurs de l’application.
        </p>
      )}

      {target && (
        <Modal
          title="Revenir à cet état ?"
          onClose={() => setTarget(null)}
          width={580}
          footer={
            <>
              <Button variant="ghost" disabled={restore.isPending} onClick={() => setTarget(null)}>
                Annuler
              </Button>
              <Button
                variant="danger"
                disabled={restore.isPending}
                onClick={() => restore.mutate(target.id)}
              >
                {restore.isPending ? 'Retour en cours…' : 'Revenir à cet état'}
              </Button>
            </>
          }
        >
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            <dl className="kv">
              <dt>Point du</dt>
              <dd className="num">{dateTime(target.createdAt)}</dd>
              <dt>État gardé</dt>
              <dd>{target.reason}</dd>
              <dt>Phase à cet instant</dt>
              <dd>{toLabel(CAMPAIGN_STATUS_LABELS, target.campaignStatus)}</dd>
            </dl>
            <Alert tone="warning" title="Toute la campagne revient à cet état">
              <ul className="stack" style={{ gap: 'var(--space-1)' }}>
                <li>
                  La phase redevient «&nbsp;
                  {toLabel(CAMPAIGN_STATUS_LABELS, target.campaignStatus)}&nbsp;».
                </li>
                <li>
                  Référentiels, stock ERP, journaux, feuilles, arbitrages, consolidation,
                  ajustements et causes reprennent leur contenu d’alors.
                </li>
                <li>Tout ce qui a été fait depuis ce point est défait.</li>
              </ul>
            </Alert>
            <Alert tone="info" title="Ce retour se défait">
              Un point est pris juste avant : y revenir remet la campagne dans son état
              actuel. Le journal d’audit garde tout, ce retour compris.
            </Alert>
          </div>
        </Modal>
      )}
    </div>
  )
}
