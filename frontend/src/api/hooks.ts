import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getJSON, postJSON } from './client'
import type { AdvisorPage, DecisionView, Floor, HatcherySettings, RunComparison, RunDetail, RunImport, RunView, SetupView, TankDetail, WaterImport } from './types'

export function useFloor() {
  return useQuery({
    queryKey: ['floor'],
    queryFn: () => getJSON<Floor>('/api/floor'),
    refetchInterval: 60_000,
  })
}

export function useTank(tankId: string | null | undefined) {
  return useQuery({
    queryKey: ['tank', tankId],
    queryFn: () => getJSON<TankDetail>(`/api/tanks/${tankId}`),
    enabled: !!tankId,
    placeholderData: keepPreviousData,
  })
}

export function useHatcherySettings() {
  return useQuery({ queryKey: ['settings'], queryFn: () => getJSON<HatcherySettings>('/api/settings') })
}

/** Everything a saved check, decision or batch change can touch. */
export function useInvalidateAll() {
  const client = useQueryClient()
  return () =>
    Promise.all(
      [['floor'], ['tank'], ['tanks'], ['decisions'], ['checks'], ['check'], ['photos-tree'], ['advisor'], ['setup'], ['water-imports'], ['runs'], ['run'], ['run-imports'], ['run-compare']].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    )
}

export type DecisionVerb = 'approve' | 'dismiss' | 'undo'

export function useDecide() {
  const invalidate = useInvalidateAll()
  return useMutation({
    mutationFn: ({ action, verb, note }: { action: DecisionView; verb: DecisionVerb; note?: string }) => {
      if (action.id === null) {
        // A suggestion gets its row when someone answers it
        return postJSON<DecisionView>('/api/advisor/answer', {
          action: action.action,
          tank_id: action.tank_id,
          verb,
          text: action.action === 'claude_suggestion' ? action.title : null,
        })
      }
      return postJSON<DecisionView>(`/api/decisions/${action.id}/${verb}`, verb === 'undo' ? undefined : { note: note ?? null })
    },
    onSettled: () => invalidate(),
  })
}

export function useAdvisor() {
  return useQuery({ queryKey: ['advisor'], queryFn: () => getJSON<AdvisorPage>('/api/advisor') })
}

export function useSetPlant() {
  const invalidate = useInvalidateAll()
  return useMutation({
    mutationFn: (change: { buffer?: string; disinfectant?: string }) => postJSON('/api/advisor/plant', change),
    onSettled: () => invalidate(),
  })
}

export interface ClaudeStatus {
  enabled: boolean
  model: string
  used_today: number
  limit: number
}

export function useClaudeStatus() {
  return useQuery({ queryKey: ['claude-status'], queryFn: () => getJSON<ClaudeStatus>('/api/claude/status'), staleTime: 30_000 })
}

export function useSetup() {
  return useQuery({ queryKey: ['setup'], queryFn: () => getJSON<SetupView>('/api/setup') })
}

export function useWaterImports() {
  return useQuery({ queryKey: ['water-imports'], queryFn: () => getJSON<{ imports: WaterImport[] }>('/api/water/imports') })
}

export function useRuns() {
  return useQuery({ queryKey: ['runs'], queryFn: () => getJSON<{ runs: RunView[] }>('/api/runs') })
}

export function useRun(runId: string | undefined) {
  return useQuery({ queryKey: ['run', runId], queryFn: () => getJSON<RunDetail>(`/api/runs/${runId}`), enabled: !!runId })
}

export function useRunImports() {
  return useQuery({ queryKey: ['run-imports'], queryFn: () => getJSON<{ imports: RunImport[] }>('/api/runs/imports') })
}

export function useRunComparison() {
  return useQuery({ queryKey: ['run-compare'], queryFn: () => getJSON<RunComparison>('/api/runs/compare') })
}

export interface SessionState {
  required: boolean
  signed_in: boolean
}

export function useSession() {
  return useQuery({ queryKey: ['session'], queryFn: () => getJSON<SessionState>('/api/session'), staleTime: Infinity })
}

export function useSignIn() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (code: string) => postJSON<SessionState>('/api/session', { code }),
    onSuccess: (session) => {
      client.setQueryData(['session'], session)
      return client.invalidateQueries({ predicate: (query) => query.queryKey[0] !== 'session' })
    },
  })
}

export function useSignOut() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => postJSON<SessionState>('/api/session', undefined, 'DELETE'),
    onSuccess: (session) => {
      // Nothing from the hatchery stays in memory on a shared screen
      client.clear()
      client.setQueryData(['session'], session)
    },
  })
}
