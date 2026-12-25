import type { ReactNode } from 'react'

/** A real screenshot, with private details already hidden in the image. */
export type Screenshot = { src: string; alt: string; width: number; height: number }

type FigureProps = {
  /** What the picture shows, in words: read by screen readers, since drawings are hidden from them. */
  caption: ReactNode
  /** Whose screen it is. Drawings of Meta's screens say that the real one may look different. */
  source: 'upchatz' | 'meta'
  /** A drawn screen (`illustrations/`); ignored when `screenshot` is given. */
  children?: ReactNode
  screenshot?: Screenshot
}

export const META_ILLUSTRATION_NOTE = 'Illustration: Meta’s screen may look different'

/** A picture in a guide: a drawn screen in HTML and CSS, or a real screenshot when one is supplied. */
export function Figure({ caption, source, children, screenshot }: FigureProps) {
  return (
    <figure className="m-0">
      <div className="overflow-hidden rounded-lg border border-line bg-paper-2/70 p-3 sm:p-5">
        {screenshot ? (
          <img
            src={screenshot.src}
            alt={screenshot.alt}
            width={screenshot.width}
            height={screenshot.height}
            loading="lazy"
            decoding="async"
            className="h-auto w-full rounded-md"
          />
        ) : (
          children
        )}
      </div>
      <figcaption className="mt-2.5 text-[14px] leading-snug text-muted">
        {caption}
        {source === 'meta' && !screenshot && <span className="mt-1 block">{META_ILLUSTRATION_NOTE}</span>}
      </figcaption>
    </figure>
  )
}
