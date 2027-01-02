import type { ReactNode } from 'react'

/**
 * A code sample with its label ("cURL", "Node.js"). The box scrolls sideways on its own on phones, so
 * the page never does.
 */
export function Code({ label, children }: { label: string; children: string }) {
  return (
    <figure className="my-4">
      <figcaption className="mb-1.5 text-[13px] font-medium text-muted">{label}</figcaption>
      <pre className="overflow-x-auto rounded-lg bg-ink px-4 py-3 font-mono text-[13px] leading-relaxed text-paper">
        <code>{children}</code>
      </pre>
    </figure>
  )
}

/**
 * A field name, header or value inside a sentence: `reference`, `Retry-After`. Long ones, such as the
 * API's address, may break anywhere, so they never widen the page on a phone.
 */
export function Mono({ children }: { children: ReactNode }) {
  return <code className="rounded bg-paper-2 px-1 py-0.5 font-mono text-[0.9em] text-ink [overflow-wrap:anywhere]">{children}</code>
}
