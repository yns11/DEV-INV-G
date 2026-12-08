/**
 * Le référentiel des causes d'écart : le lire, l'allonger, le corriger.
 *
 * Il était figé à ses quatorze lignes d'origine. Or c'est en analysant — voire
 * après la clôture, en préparant la campagne suivante — qu'on s'aperçoit qu'il
 * en manque une : l'écart qu'on ne sait ranger nulle part finissait en « 99 —
 * Autre / à qualifier », et une cause qui existe mais qu'on ne peut pas nommer
 * est une cause que le plan d'action n'adressera pas.
 *
 * Ouvert à **toute phase**, clôture comprise : ajouter une cause ne change
 * aucun chiffre. Seul le droit d'écrire sur la campagne est demandé.
 *
 * Trois règles que l'écran doit dire :
 *
 *  - le référentiel est **commun à toutes les campagnes** : une cause ajoutée
 *    ici est proposée partout ;
 *  - le **code** d'une cause est définitif — c'est par lui que les écarts la
 *    désignent ;
 *  - une cause ne se supprime pas, elle se **désactive** : elle cesse d'être
 *    proposée, et reste lisible sur les écarts qui la portent.
 */

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { AssignableCause, Overview } from '../lib/types'
import {
  Alert,
  AsyncBoundary,
  Badge,
  Button,
  Card,
  Skeleton,
  Switch,
  useErrorToast,
  useToast,
} from './ui'

const EMPTY = { code: '', label: '', family: '' }

export function CauseReferential({
  campaignId,
  overview,
}: {
  campaignId: string
  overview: Overview
}) {
  const queryClient = useQueryClient()
  const toast = useToast()
  const showError = useErrorToast()
  const [draft, setDraft] = useState(EMPTY)

  const query = useQuery({
    queryKey: ['causes', campaignId, 'all'],
    queryFn: () => api.allCauses(campaignId),
  })

  // Les deux listes de causes — celle-ci et celle qu'on propose à
  // l'affectation — partagent le préfixe de clé : une seule invalidation les
  // rafraîchit toutes les deux, et une cause ajoutée est proposée aussitôt.
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ['causes', campaignId] })

  const create = useMutation({
    mutationFn: () =>
      api.createCause(campaignId, {
        code: draft.code.trim(),
        label: draft.label.trim(),
        family: draft.family.trim(),
      }),
    onSuccess: (cause) => {
      setDraft(EMPTY)
      refresh()
      toast.success(`Cause ${cause.code} ajoutée`, 'Elle est proposée dès maintenant, sur toutes les campagnes.')
    },
    onError: (error) => showError(error, 'Cause non ajoutée'),
  })

  const update = useMutation({
    mutationFn: ({ code, ...body }: { code: string; label?: string; family?: string; active?: boolean }) =>
      api.updateCause(campaignId, code, body),
    onSuccess: () => refresh(),
    onError: (error) => showError(error, 'Modification impossible'),
  })

  // Aucune phase ne ferme cette liste : seul le droit d'écrire compte.
  const editable = overview.access.canWrite
  const complete = draft.code.trim() !== '' && draft.label.trim() !== ''

  return (
    <Card
      title="Causes d’écart"
      message="La liste proposée quand on affecte une cause à un écart. Commune à toutes les campagnes, et modifiable à toute phase."
      flush
    >
      <AsyncBoundary query={query} skeleton={<Skeleton count={6} height={20} />}>
        {(causes) => (
          <div className="table-wrap" style={{ maxHeight: 460 }}>
            <table className="data">
              <thead>
                <tr>
                  <th style={{ width: 90 }}>Code</th>
                  <th>Libellé</th>
                  <th style={{ width: 280 }}>Famille</th>
                  <th style={{ width: 130 }}>Origine</th>
                  <th style={{ width: 130 }}>Proposée</th>
                </tr>
              </thead>
              <tbody>
                {causes.map((cause) => (
                  <CauseRow
                    key={cause.code}
                    cause={cause}
                    editable={editable}
                    pending={update.isPending}
                    onChange={(patch) => update.mutate({ code: cause.code, ...patch })}
                  />
                ))}
                {editable && (
                  <tr>
                    <td>
                      <input
                        className="input mono"
                        aria-label="Code de la nouvelle cause"
                        placeholder="14"
                        maxLength={12}
                        value={draft.code}
                        onChange={(event) => setDraft({ ...draft, code: event.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        className="input"
                        aria-label="Libellé de la nouvelle cause"
                        placeholder="Libellé de la nouvelle cause"
                        maxLength={120}
                        value={draft.label}
                        onChange={(event) => setDraft({ ...draft, label: event.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        className="input"
                        aria-label="Famille de la nouvelle cause"
                        placeholder="Famille (facultatif)"
                        maxLength={120}
                        value={draft.family}
                        onChange={(event) => setDraft({ ...draft, family: event.target.value })}
                      />
                    </td>
                    <td colSpan={2}>
                      <Button
                        variant="primary"
                        size="sm"
                        disabled={!complete || create.isPending}
                        onClick={() => create.mutate()}
                      >
                        {create.isPending ? 'Ajout…' : 'Ajouter la cause'}
                      </Button>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </AsyncBoundary>
      <div style={{ padding: 'var(--space-3) var(--space-4)' }}>
        <Alert tone="info" title="Ce qu’il faut savoir">
          Le <strong>code</strong> d’une cause est définitif : c’est par lui que les
          écarts la désignent. Une cause ne se supprime pas — décochez
          «&nbsp;Proposée&nbsp;» pour qu’elle ne soit plus offerte ; elle reste
          lisible sur les écarts qui la portent déjà.
        </Alert>
      </div>
    </Card>
  )
}

function CauseRow({
  cause,
  editable,
  pending,
  onChange,
}: {
  cause: AssignableCause
  editable: boolean
  pending: boolean
  onChange: (patch: { label?: string; family?: string; active?: boolean }) => void
}) {
  return (
    <tr style={cause.active ? undefined : { opacity: 0.6 }}>
      <td className="mono">{cause.code}</td>
      <td>
        <input
          className="input"
          aria-label={`Libellé de la cause ${cause.code}`}
          /* Non contrôlé, et remonté quand la valeur du serveur change : même
             raison que la colonne Commentaire de la vue Causes. */
          key={`label:${cause.label}`}
          defaultValue={cause.label}
          disabled={!editable}
          maxLength={120}
          onKeyDown={(event) => {
            if (event.key === 'Enter') event.currentTarget.blur()
          }}
          onBlur={(event) => {
            const label = event.target.value.trim()
            // Un libellé vidé n'est pas enregistré : le champ reprend sa valeur.
            if (label === '' || label === cause.label) {
              event.target.value = cause.label
              return
            }
            onChange({ label })
          }}
        />
      </td>
      <td>
        <input
          className="input"
          aria-label={`Famille de la cause ${cause.code}`}
          key={`family:${cause.family}`}
          defaultValue={cause.family}
          disabled={!editable}
          maxLength={120}
          onKeyDown={(event) => {
            if (event.key === 'Enter') event.currentTarget.blur()
          }}
          onBlur={(event) => {
            const family = event.target.value.trim()
            if (family === cause.family) return
            onChange({ family })
          }}
        />
      </td>
      <td>
        <Badge tone={cause.is_builtin ? 'neutral' : 'accent'}>
          {cause.is_builtin ? 'Standard' : 'Ajoutée'}
        </Badge>
      </td>
      <td>
        <Switch
          checked={cause.active}
          disabled={!editable || pending}
          onChange={(active) => onChange({ active })}
          label={cause.active ? 'Oui' : 'Non'}
        />
      </td>
    </tr>
  )
}
