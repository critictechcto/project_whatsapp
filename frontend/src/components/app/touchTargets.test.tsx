import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { Button } from './Button'
import { Checkbox, Switch } from './Checkbox'
import { Combobox } from './Combobox'
import { DateTimePicker } from './DateTimePicker'
import { Dialog } from './Dialog'
import { DropdownMenu } from './DropdownMenu'
import { Input, Select, Textarea } from './Input'
import { buttonClasses, choiceHitAreaClasses, controlClasses, tabClasses, type ButtonSize, type ButtonVariant } from './styles'
import { Tabs } from './Tabs'
import { ToastProvider } from './Toast'
import { useToast } from './toastContext'

/*
 * jsdom can't evaluate `(pointer: coarse)`, so these check that every control of the kit carries the
 * classes that give it a 44 px target on touch screens: `touch-target` (an invisible 44 px hit area,
 * app.css) or a `pointer-coarse:` size. Mouse sizes stay as they were.
 */
const TOUCH_HEIGHT = /\bpointer-coarse:(min-h-11|h-11|py-3)\b/

function hasTouchTarget(element: Element) {
  return element.classList.contains('touch-target') || TOUCH_HEIGHT.test(element.className)
}

describe('touch targets', () => {
  it('gives every button size under 44 px a touch hit area and keeps the mouse size', () => {
    const expected: Record<ButtonSize, string> = { sm: 'h-8', md: 'h-10', lg: 'h-11', icon: 'size-10', 'icon-sm': 'size-8' }
    for (const [size, mouseSize] of Object.entries(expected) as Array<[ButtonSize, string]>) {
      const classes = buttonClasses('primary', size).split(' ')
      expect(classes).toContain(mouseSize)
      // `lg` is already 44 px tall.
      if (size !== 'lg') expect(classes, size).toContain('touch-target')
    }
  })

  it('gives every variant a touch hit area, link buttons (which take no size) included', () => {
    const variants: ButtonVariant[] = ['primary', 'secondary', 'ghost', 'danger', 'link']
    for (const variant of variants) {
      const classes = buttonClasses(variant, 'md').split(' ')
      expect(classes, variant).toContain('touch-target')
    }
    render(
      <Button variant="link" onClick={() => undefined}>
        Resend
      </Button>,
    )
    expect(screen.getByRole('button', { name: 'Resend' })).toHaveClass('touch-target')
  })

  it('grows inputs, selects and textareas to 44 px on a coarse pointer', () => {
    expect(controlClasses.split(' ')).toContain('pointer-coarse:min-h-11')
    render(
      <>
        <Input aria-label="Name" />
        <Input aria-label="Search" prefix="+91" />
        <Select aria-label="City" options={[{ value: 'pune', label: 'Pune' }]} />
        <Textarea aria-label="Note" rows={1} />
      </>,
    )
    // The mouse height stays 40 px.
    for (const name of ['Name', 'Search']) expect(screen.getByRole('textbox', { name }), name).toHaveClass('h-10', 'pointer-coarse:min-h-11')
    expect(screen.getByRole('combobox', { name: 'City' })).toHaveClass('h-10', 'pointer-coarse:min-h-11')
    expect(screen.getByRole('textbox', { name: 'Note' })).toHaveClass('pointer-coarse:min-h-11')
  })

  it('makes tabs and the section navs 44 px tall on a coarse pointer', () => {
    expect(tabClasses(true).split(' ')).toEqual(expect.arrayContaining(['h-10', 'pointer-coarse:h-11', 'text-ink']))
    expect(tabClasses(false).split(' ')).toEqual(expect.arrayContaining(['h-10', 'pointer-coarse:h-11', 'text-muted']))
    render(
      <Tabs
        label="Status"
        items={[
          { value: 'open', label: 'Open' },
          { value: 'closed', label: 'Closed' },
        ]}
        value="open"
        onValueChange={() => undefined}
      />,
    )
    for (const tab of screen.getAllByRole('tab')) expect(tab).toHaveClass('pointer-coarse:h-11')
  })

  it('makes date and time inputs 44 px tall on a coarse pointer', () => {
    const { container } = render(<DateTimePicker value="2026-12-28T04:30:00Z" onChange={() => undefined} timeZone="Asia/Kolkata" />)
    const inputs = container.querySelectorAll('input')
    expect(inputs).toHaveLength(2)
    for (const input of inputs) expect(input).toHaveClass('pointer-coarse:min-h-11')
  })

  it('sizes the combobox, its options and its chip remove buttons for touch', async () => {
    const user = userEvent.setup()
    render(
      <Combobox
        multiple
        aria-label="Cities"
        options={[
          { value: 'mumbai', label: 'Mumbai' },
          { value: 'pune', label: 'Pune' },
        ]}
        value={['mumbai']}
        onChange={() => undefined}
      />,
    )
    const input = screen.getByRole('combobox', { name: 'Cities' })
    // The field box (the input's wrapper) carries the control classes.
    expect(input.parentElement).toHaveClass('pointer-coarse:min-h-11')
    // The remove button grows inside its chip (no 44 px hit area reaching the next chip or the input).
    const remove = screen.getByRole('button', { name: 'Remove Mumbai' })
    expect(remove).toHaveClass('size-5', 'pointer-coarse:size-8')
    expect(remove).not.toHaveClass('touch-target')
    expect(remove.parentElement).toHaveClass('pointer-coarse:h-8')
    await user.click(input)
    for (const option of screen.getAllByRole('option')) expect(hasTouchTarget(option)).toBe(true)
  })

  it('makes dropdown menu items 44 px tall on a coarse pointer', async () => {
    const user = userEvent.setup()
    render(
      <DropdownMenu
        trigger="Actions"
        items={[
          { id: 'edit', label: 'Edit', onSelect: () => undefined },
          { id: 'delete', label: 'Delete', onSelect: () => undefined, danger: true },
        ]}
      />,
    )
    const trigger = screen.getByRole('button', { name: 'Actions' })
    expect(trigger).toHaveClass('touch-target')
    await user.click(trigger)
    const items = await screen.findAllByRole('menuitem')
    expect(items).toHaveLength(2)
    for (const item of items) expect(item).toHaveClass('pointer-coarse:min-h-11')
  })

  it('gives the dialog close button a touch hit area', () => {
    render(
      <Dialog open onOpenChange={() => undefined} title="Rename">
        <p>Body</p>
      </Dialog>,
    )
    expect(screen.getByRole('button', { name: 'Close' })).toHaveClass('touch-target')
  })

  it('gives the toast close button a touch hit area', async () => {
    // Rendered without the modal dialog: an open dialog hides the rest of the page from the
    // accessibility tree, so the trigger couldn't be found by role.
    const user = userEvent.setup()
    function ToastTrigger() {
      const { toast } = useToast()
      return (
        <button type="button" onClick={() => toast({ title: 'Saved', duration: 0 })}>
          Show toast
        </button>
      )
    }
    render(
      <ToastProvider>
        <ToastTrigger />
      </ToastProvider>,
    )
    await user.click(screen.getByRole('button', { name: 'Show toast' }))
    expect(await screen.findByRole('button', { name: 'Dismiss notification' })).toHaveClass('touch-target')
  })

  it('lets a tap anywhere on a checkbox row toggle it, and gives switches a hit area', () => {
    render(
      <>
        <Checkbox label="Send receipts" description="By WhatsApp" />
        <Switch checked={false} onCheckedChange={() => undefined} label="Notify me" />
      </>,
    )
    const checkbox = screen.getByRole('checkbox', { name: 'Send receipts' })
    const label = document.querySelector(`label[for="${checkbox.id}"]`)
    const row = checkbox.parentElement
    expect(row).toHaveClass('relative', 'pointer-coarse:py-3')
    // The label's ::after covers the row (the nearest positioned ancestor).
    expect(label).toHaveClass('pointer-coarse:after:absolute', 'pointer-coarse:after:inset-0')
    expect(screen.getByRole('switch', { name: 'Notify me' })).toHaveClass('touch-target')
  })
})

describe('choiceHitAreaClasses', () => {
  it('gives a bare checkbox a 44 px hit area through its wrapping label, keeping it accessible by its own name', async () => {
    const user = userEvent.setup()
    render(
      <label className={choiceHitAreaClasses}>
        <input type="checkbox" aria-label="Select Asha" />
      </label>,
    )
    expect(choiceHitAreaClasses.split(' ')).toContain('touch-target')
    const box = screen.getByRole('checkbox', { name: 'Select Asha' })
    expect(box.closest('label')).toHaveClass('touch-target')
    // A tap on the label (where the hit area lives) toggles the box.
    await user.click(box.closest('label')!)
    expect(box).toBeChecked()
  })
})
