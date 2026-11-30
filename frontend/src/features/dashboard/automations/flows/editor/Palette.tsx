import type { DragEvent } from 'react'
import type { FlowNodeType } from '../api'
import { nodeTypeInfo, paletteGroups, paletteTypes } from './nodeTypes'
import { PALETTE_MIME } from './paletteDrag'

type PaletteProps = {
  /** Adds the step below the selected one (or at the end). */
  onAdd: (type: FlowNodeType) => void
  hasSelection: boolean
}

export function Palette({ onAdd, hasSelection }: PaletteProps) {
  const onDragStart = (event: DragEvent, type: FlowNodeType) => {
    event.dataTransfer.setData(PALETTE_MIME, type)
    event.dataTransfer.effectAllowed = 'copy'
  }

  return (
    <nav aria-label="Steps" className="flex h-full min-h-0 flex-col">
      <div className="border-b border-line px-4 py-3">
        <h2 className="font-display text-base font-semibold text-ink">Steps</h2>
        <p className="mt-0.5 text-[12px] leading-snug text-muted">
          Drag onto the canvas, or click to add {hasSelection ? 'below the selected step' : 'at the end'}.
        </p>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-3">
        {paletteGroups.map((group) => {
          const types = paletteTypes.filter((type) => nodeTypeInfo[type].group === group.id)
          if (!types.length) return null
          return (
            <section key={group.id} className="mb-3" aria-labelledby={`palette-${group.id}`}>
              <h3 id={`palette-${group.id}`} className="px-2 pb-1 font-mono text-[12px] uppercase tracking-[0.12em] text-muted">
                {group.label}
              </h3>
              <ul className="flex flex-col">
                {types.map((type) => {
                  const info = nodeTypeInfo[type]
                  const Icon = info.icon
                  return (
                    <li key={type}>
                      <button
                        type="button"
                        draggable
                        onDragStart={(event) => onDragStart(event, type)}
                        onClick={() => onAdd(type)}
                        title={info.description}
                        aria-label={`Add ${info.label}`}
                        className="flex min-h-11 w-full cursor-grab items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-[13px] text-ink-2 transition-colors hover:bg-paper-2 focus-visible:outline-2 focus-visible:outline-accent active:cursor-grabbing"
                      >
                        <span className="grid size-7 shrink-0 place-items-center rounded-md bg-accent-soft text-accent-2">
                          <Icon className="size-3.5" aria-hidden="true" />
                        </span>
                        <span className="min-w-0">
                          <span className="block truncate font-medium text-ink">{info.label}</span>
                          <span className="block truncate text-[12px] text-muted">{info.description}</span>
                        </span>
                      </button>
                    </li>
                  )
                })}
              </ul>
            </section>
          )
        })}
      </div>
    </nav>
  )
}
