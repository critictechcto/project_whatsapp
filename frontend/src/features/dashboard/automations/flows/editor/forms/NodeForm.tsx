import { zodResolver } from '@hookform/resolvers/zod'
import { useEffect, useRef, useState } from 'react'
import { FormProvider, useForm, type FieldValues, type Resolver } from 'react-hook-form'
import type { z } from 'zod'
import type { FlowNodeType } from '../../api'
import { configSchemas, normalizeConfig, withDefaults } from '../configSchemas'
import type { NodeConfig } from '../nodeTypes'
import { AssignForm, HandoverForm, SetContactFieldForm, TagsForm } from './ContactForms'
import { AskQuestionForm, ConditionForm, EndForm, GoToFlowForm, SendStoreForm, StartForm, WaitForm } from './LogicForms'
import { OptInForm, SendButtonsForm, SendListForm, SendMessageForm, SendTemplateForm } from './MessageForms'

type NodeFormProps = {
  type: FlowNodeType
  config: NodeConfig
  readOnly: boolean
  /** Variables saved before this step. */
  variables: readonly string[]
  /** Every variable saved in the flow. */
  flowVariables: readonly string[]
  flowId: string
  onChange: (config: NodeConfig) => void
}

/** The inspector form of one step. Changes go to the graph as they are typed. */
export function NodeForm({ type, config, readOnly, variables, flowVariables, flowId, onChange }: NodeFormProps) {
  const [defaults] = useState(() => withDefaults(type, config))
  const form = useForm<FieldValues>({
    resolver: zodResolver(configSchemas[type] as unknown as z.ZodType<FieldValues, FieldValues>) as Resolver<FieldValues>,
    defaultValues: defaults,
    mode: 'onChange',
  })
  const onChangeRef = useRef(onChange)
  useEffect(() => {
    onChangeRef.current = onChange
  })

  useEffect(() => {
    // Show problems with a saved step straight away; a new, empty step stays quiet until edited.
    if (JSON.stringify(normalizeConfig(type, defaults)) !== JSON.stringify(normalizeConfig(type, withDefaults(type, {})))) void form.trigger()
    const subscription = form.subscribe({
      formState: { values: true },
      callback: ({ values }) => onChangeRef.current(normalizeConfig(type, structuredClone(values) as NodeConfig)),
    })
    return subscription
  }, [form, type, defaults])

  const props = { variables, readOnly }
  return (
    <FormProvider {...form}>
      <form noValidate onSubmit={(event) => event.preventDefault()} aria-label="Step settings">
        <fieldset disabled={readOnly} className="flex min-w-0 flex-col gap-5">
          {type === 'start' && <StartForm {...props} />}
          {type === 'send_message' && <SendMessageForm {...props} />}
          {type === 'send_buttons' && <SendButtonsForm {...props} />}
          {type === 'send_list' && <SendListForm {...props} />}
          {type === 'opt_in_request' && <OptInForm {...props} />}
          {type === 'send_template' && <SendTemplateForm {...props} />}
          {type === 'ask_question' && <AskQuestionForm {...props} />}
          {type === 'condition' && <ConditionForm {...props} flowVariables={flowVariables} />}
          {(type === 'add_tags' || type === 'remove_tags') && <TagsForm {...props} remove={type === 'remove_tags'} />}
          {type === 'set_contact_field' && <SetContactFieldForm {...props} />}
          {type === 'assign' && <AssignForm {...props} />}
          {type === 'handover' && <HandoverForm {...props} />}
          {type === 'send_store' && <SendStoreForm {...props} />}
          {type === 'wait' && <WaitForm {...props} />}
          {type === 'go_to_flow' && <GoToFlowForm {...props} flowId={flowId} />}
          {type === 'end' && <EndForm />}
        </fieldset>
      </form>
    </FormProvider>
  )
}
