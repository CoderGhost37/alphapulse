import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { refusal } from './ledger'
import type { components } from './schema'

export type CasImport = components['schemas']['CasImportOut']
export type CasScheme = components['schemas']['CasSchemeOut']
export type CasImportRecord = components['schemas']['CasImportRecordOut']

// The api refuses a statement over 16 MiB; a Detailed CAS since inception is well under.
const MAX_CAS_BYTES = 16 * 1024 * 1024

/** The latest CAS imports, newest first. */
export function useCasImports() {
  return useQuery({
    queryKey: ['cas', 'imports'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/cas/imports')
      if (error || !response.ok) throw new Error('The earlier imports could not be loaded.')
      return data
    },
  })
}

/** The statement and its password, which the card holds until the import is done. */
export type CasSecret = { file: File; password: string }
/** Where the card puts the statement and its password, and empties once it lets go of them. */
export type CasHolder = { current: CasSecret | null }
export type CasRequest = { check: boolean; digest?: string }

/**
 * Sends the statement and its password as one form. With `check` the api only says what an
 * import would do. With `digest` it imports only what the check said it would. The statement
 * and the password are read from `holder` when the form is sent. TanStack Query keeps a
 * mutation's variables and its function after the request, so neither holds them: the function
 * holds only the holder, which the card empties.
 */
export function useUploadCas(holder: CasHolder) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ check, digest }: CasRequest): Promise<CasImport> => {
      const held = holder.current
      if (held === null) throw new Error('Choose the statement and type its password.')
      const { file, password } = held
      if (file.size > MAX_CAS_BYTES) throw new Error('The file is larger than 16 MiB, so it is not a CAS.')
      const form = new FormData()
      form.append('file', file, file.name)
      form.append('password', password)
      if (digest) form.append('digest', digest)
      const { data, error, response } = await api.POST('/api/cas/imports', {
        params: { query: { check } },
        body: { file: '', password: '' },
        // The browser sets the multipart boundary itself.
        bodySerializer: () => form,
      })
      if (error || !response.ok) throw refusal(error, 'The statement could not be read.')
      return data
    },
    onSuccess: async (result) => {
      if (result.checked_only) return
      // A confirmed import changes what the fund advice withholds, even when it only blocked.
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['holdings'] }),
        queryClient.invalidateQueries({ queryKey: ['cas'] }),
        queryClient.invalidateQueries({ queryKey: ['mutual-funds', 'advice'] }),
      ])
    },
  })
}
