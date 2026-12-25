import { CircleCheck } from 'lucide-react'
import { Children, isValidElement, type ReactNode } from 'react'
import { StepNumber } from './context'

type StepProps = {
  /** What to do, as an instruction: "Press Create account". */
  title: ReactNode
  /** What the reader should see once the step worked. */
  see?: ReactNode
  children?: ReactNode
}

/** One step of a `Steps` sequence: a direct child of `Steps`, which reads its props and numbers it. */
export function Step(_props: StepProps): ReactNode {
  return null
}

/**
 * A numbered sequence of steps: each has an instruction, its details (often a drawn screen with the
 * button to press marked with the step's number) and a "You should see" check, so the reader knows the
 * step worked before going on. Numbers restart in each sequence.
 */
export function Steps({ children, label }: { children: ReactNode; label?: string }) {
  const steps = Children.toArray(children).filter(isValidElement<StepProps>)
  return (
    <ol aria-label={label} className="mt-7 list-none p-0">
      {steps.map((step, index) => {
        const number = index + 1
        const last = index === steps.length - 1
        const { title, see, children: body } = step.props
        return (
          <li key={step.key ?? index} className="relative grid grid-cols-[2.25rem_minmax(0,1fr)] gap-x-4 pb-11 last:pb-0 max-sm:gap-x-3">
            {/* The rail joining this step's number to the next one. */}
            {!last && <span aria-hidden="true" className="absolute bottom-0 left-[1.125rem] top-10 w-px -translate-x-1/2 bg-line" />}
            <span
              aria-hidden="true"
              className="relative grid size-9 place-items-center rounded-full border-[1.5px] border-ink bg-paper font-display text-[16px] font-semibold tabular-nums text-ink"
            >
              {number}
            </span>
            <div className="min-w-0 pt-1">
              <h3 className="font-display text-[1.16rem] font-semibold leading-snug tracking-[-0.012em] text-ink text-pretty md:text-[1.22rem]">
                <span className="sr-only">Step {number}: </span>
                {title}
              </h3>
              <StepNumber value={number}>
                {body && <div className="mt-2.5 space-y-4">{body}</div>}
              </StepNumber>
              {see && (
                <div className="mt-4 flex gap-3 rounded-md border border-accent/25 bg-accent-soft/45 px-4 py-3">
                  <CircleCheck aria-hidden="true" className="mt-[3px] size-[18px] shrink-0 text-accent-2" />
                  <p className="min-w-0 text-[15.5px] leading-[1.6] text-ink">
                    <strong className="font-semibold">You should see</strong> {see}
                  </p>
                </div>
              )}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
