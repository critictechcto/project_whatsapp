import { site } from '../../config/site'
import { cn } from '../../lib/cn'
import {
  BUBBLE_PATH,
  BUBBLE_STROKE,
  LOGO_GREEN,
  LOGO_VIEWBOX,
  MARK_DARK_PATH,
  MARK_GREEN_PATH,
  WORD_DARK_PATH,
  WORD_GREEN_PATH,
} from './logoPaths'

const HEIGHT = 28
const WIDTH = Math.round((LOGO_VIEWBOX.width / LOGO_VIEWBOX.height) * HEIGHT)

/**
 * The UpChatz logo: the chat-bubble mark and the lowercase wordmark, one SVG with a fixed size (no
 * layout shift, no box behind it). Dark parts use the ink token; the green is the logo's own.
 * Pass a height class (e.g. `h-6 w-auto`) to resize it.
 */
export function Logo({ className }: { className?: string }) {
  return (
    <svg
      viewBox={`0 0 ${LOGO_VIEWBOX.width} ${LOGO_VIEWBOX.height}`}
      width={WIDTH}
      height={HEIGHT}
      role="img"
      aria-label={site.name}
      className={cn('block shrink-0', className)}
    >
      <path
        d={BUBBLE_PATH}
        fill="none"
        className="stroke-ink"
        strokeWidth={BUBBLE_STROKE}
        strokeLinejoin="round"
      />
      <path d={MARK_DARK_PATH + WORD_DARK_PATH} className="fill-ink" />
      <path d={MARK_GREEN_PATH + WORD_GREEN_PATH} fill={LOGO_GREEN} />
    </svg>
  )
}
