/**
 * Shape of a template's header picture.
 *
 * Meta's docs give no recommended size or ratio for header pictures (checked December 2026: the
 * template media and marketing messages pages), and say header images are no longer cropped
 * automatically. 1.91:1 is what most WhatsApp providers recommend, so it is a guideline, not a
 * rule: nothing is ever refused for its shape. The preview crops header pictures to the same ratio.
 */
export const HEADER_IMAGE_RATIO = 1.91

/** Shown under every header picture upload (template samples and every sender). */
export const HEADER_IMAGE_TIP = 'Best shape: wide, about 1.91:1 (for example 1200 × 628 px). WhatsApp may crop the edges, so keep text in the middle.'

/** Narrower than this counts as square or tall. */
const SQUARE_OR_TALL_BELOW = 1.2

/** A gentle note for a square or tall picture, or null when its shape is fine. Never blocks. */
export function headerImageShapeNote({ width, height }: { width: number; height: number }): string | null {
  if (!(width > 0) || !(height > 0)) return null
  const ratio = width / height
  if (ratio >= SQUARE_OR_TALL_BELOW) return null
  const shape = ratio < 0.95 ? 'taller than it is wide' : 'square'
  return `This picture is ${shape}, so WhatsApp may cut off its top and bottom. You can still use it; a wide picture fits best.`
}
