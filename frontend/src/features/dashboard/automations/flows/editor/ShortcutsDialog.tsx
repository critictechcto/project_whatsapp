import { Fragment, useMemo } from 'react'
import { Dialog } from '../../../../../components/app'
import { isMacPlatform, shortcutGroups } from './shortcuts'

function Key({ label }: { label: string }) {
  return <kbd className="inline-flex min-w-6 items-center justify-center rounded-md border border-line bg-paper px-1.5 py-0.5 font-mono text-[12px] text-ink shadow-[0_1px_0_var(--color-line)]">{label}</kbd>
}

export function ShortcutsDialog({ open, onOpenChange, readOnly }: { open: boolean; onOpenChange: (open: boolean) => void; readOnly: boolean }) {
  const mod = useMemo(() => (isMacPlatform() ? '⌘' : 'Ctrl'), [])
  const groups = shortcutGroups
    .map((group) => ({ ...group, rows: group.rows.filter((row) => !(readOnly && row.editOnly)) }))
    .filter((group) => group.rows.length > 0)

  return (
    <Dialog open={open} onOpenChange={onOpenChange} size="lg" title="Keyboard shortcuts" description="Shortcuts work when you’re not typing in a field.">
      <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
        {groups.map((group) => (
          <section key={group.title} aria-label={group.title}>
            <h3 className="mb-2 font-mono text-[12px] uppercase tracking-[0.08em] text-muted">{group.title}</h3>
            <dl className="grid gap-2">
              {group.rows.map((row) => (
                <div key={row.label} className="flex items-start justify-between gap-3">
                  <dt className="text-[13px] leading-snug text-ink">{row.label}</dt>
                  <dd className="flex shrink-0 flex-wrap items-center justify-end gap-1 text-[12px] text-muted">
                    {row.keys.map((combo, index) => (
                      <Fragment key={combo.join('+')}>
                        {index > 0 && <span>or</span>}
                        <span className="inline-flex items-center gap-0.5">
                          {combo.map((key) => (
                            <Key key={key} label={key === 'Mod' ? mod : key} />
                          ))}
                        </span>
                      </Fragment>
                    ))}
                  </dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
      </div>
    </Dialog>
  )
}
