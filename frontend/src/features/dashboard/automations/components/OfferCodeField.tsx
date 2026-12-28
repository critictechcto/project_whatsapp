import type { ComponentProps } from 'react'
import { Field, Input, OFFER_CODE_MAX_LENGTH } from '../../../../components/app'

type OfferCodeFieldProps = Omit<ComponentProps<typeof Input>, 'maxLength'> & {
  buttonText: string
  example?: string
  error?: string
}

/** One fixed offer code for a copy-code button, the same for everyone the rule or step sends to. */
export function OfferCodeField({ buttonText, example, error, ...input }: OfferCodeFieldProps) {
  return (
    <Field
      label="Offer code"
      hint={`The same code for everyone. Customers tap “${buttonText}” to copy it. Up to ${OFFER_CODE_MAX_LENGTH} characters, no spaces.`}
      error={error}
      required
    >
      <Input placeholder={example} maxLength={OFFER_CODE_MAX_LENGTH} autoCapitalize="characters" spellCheck={false} autoComplete="off" {...input} />
    </Field>
  )
}
