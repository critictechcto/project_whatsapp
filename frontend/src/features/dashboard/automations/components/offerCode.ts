import type { MessageTemplate } from '../../../../api/types'
import { templateVariables, type TemplateButtonVariable } from '../../../../components/app/whatsapp/template'

/** The template's copy-code button, if it has one. */
export function offerCodeButton(template: Pick<MessageTemplate, 'components'>): TemplateButtonVariable | undefined {
  return templateVariables(template).buttons.find((button) => button.kind === 'copy_code')
}

/**
 * Why rules and flow steps can't send a template: they fill body variables, the header file and
 * an offer code, but not a text-header variable or a website button's variable.
 */
export function automationTemplateProblem(template: Pick<MessageTemplate, 'components'>): string | null {
  const spec = templateVariables(template)
  if (spec.header.names.length > 0 || spec.buttons.some((button) => button.kind === 'url')) {
    return "Rules and flows can't fill a header variable or a website button with a variable. Choose another template."
  }
  return null
}
