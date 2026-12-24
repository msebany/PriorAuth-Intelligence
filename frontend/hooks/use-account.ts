"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import {
  api,
  ApiError,
  unwrap,
  type Me,
  type PasswordChangeRequest,
  type ProfileRequest,
  type UserSession,
} from "@/lib/api/client"

/**
 * My account's data (Reviewer Accounts Guide ch. 10): GET /me, the POST /me/* calls and the
 * session list (GET /me/sessions, POST /me/sessions/{id}/revoke, ACC-19),
 * through the /api proxy like hooks/use-admin.ts. FastAPI acts only on the signed-in person
 * (account:self); nothing here sends a user id. Passwords travel in the mutation body only and
 * are never put in the query cache.
 */

export const accountKeys = {
  me: ["me"] as const,
  sessions: ["me", "sessions"] as const,
}

/** GET /me: the signed-in person's own account. */
export function useMe() {
  return useQuery<Me, ApiError>({
    queryKey: accountKeys.me,
    queryFn: async ({ signal }) => unwrap(await api.GET("/me", { signal })),
  })
}

/** POST /me/profile: change the display name (trimmed by the server too). */
export function useUpdateProfile() {
  const client = useQueryClient()
  return useMutation<Me, ApiError, ProfileRequest>({
    mutationFn: async (body) => unwrap(await api.POST("/me/profile", { body })),
    onSuccess: (me) => client.setQueryData(accountKeys.me, me),
  })
}

/** POST /me/password: on success every session ends, this one too (sign in again). */
export function useChangePassword() {
  return useMutation<void, ApiError, PasswordChangeRequest>({
    mutationFn: async (body) => {
      unwrap(await api.POST("/me/password", { body }))
    },
  })
}

/** POST /me/sign-out-everywhere: ends every session of mine, this one too. */
export function useSignOutEverywhere() {
  return useMutation<void, ApiError, void>({
    mutationFn: async () => {
      unwrap(await api.POST("/me/sign-out-everywhere"))
    },
  })
}

/** GET /me/sessions: my sign-ins, newest first; `current` marks this device. */
export function useMySessions() {
  return useQuery<UserSession[], ApiError>({
    queryKey: accountKeys.sessions,
    queryFn: async ({ signal }) => unwrap(await api.GET("/me/sessions", { signal })).items,
  })
}

/** POST /me/sessions/{id}/revoke: sign out one of my devices (at its next request). */
export function useRevokeSession() {
  const client = useQueryClient()
  return useMutation<void, ApiError, string>({
    mutationFn: async (sessionId) => {
      unwrap(
        await api.POST("/me/sessions/{session_id}/revoke", {
          params: { path: { session_id: sessionId } },
        })
      )
    },
    onSettled: () => client.invalidateQueries({ queryKey: accountKeys.sessions }),
  })
}
