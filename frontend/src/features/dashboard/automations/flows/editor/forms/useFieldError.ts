import { get, useFormContext } from 'react-hook-form'

/** The message at a dotted path of an error object, if any. */
export function errorAt(errors: unknown, name: string): string | undefined {
  const error: unknown = get(errors, name)
  const message = typeof error === 'object' && error !== null ? (error as { message?: unknown }).message : undefined
  return typeof message === 'string' ? message : undefined
}

/** The error message at a dotted path of the form, if any. */
export function useFieldError(name: string): string | undefined {
  const {
    formState: { errors },
  } = useFormContext()
  return errorAt(errors, name)
}
