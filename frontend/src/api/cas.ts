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

export type CasUpload = { file: File; password: string; check: boolean; digest?: string }

/**
 * Sends the statement and its password as one form. With `check` the api only says what an
 * import would do. With `digest` it imports only the statement that was checked.
 */
export function useUploadCas() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ file, password, check, digest }: CasUpload): Promise<CasImport> => {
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
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['holdings'] }),
        queryClient.invalidateQueries({ queryKey: ['cas'] }),
      ])
    },
  })
}
