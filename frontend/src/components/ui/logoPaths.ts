/**
 * The UpChatz logo, redrawn by hand as SVG paths from the brand artwork: a chat bubble with two dots
 * and a paper plane breaking out of its top right, then the lowercase wordmark "up" (dark) + "chatz"
 * (green). Units: the mark is 79.4 x 61.8 and the wordmark sits to its right, its x-height centred on
 * the bubble. The bubble is one stroked path (it starts at the slanted cut under the plane and ends
 * hidden beneath the plane's upper wing); the white gaps round the plane and its fold line are empty
 * space, so the logo works on any background. Icons in `public/` use the same geometry.
 */

/** The green sampled from the brand artwork. The logo's own colour, not the site's accent token. */
export const LOGO_GREEN = '#02c42a'

export const LOGO_VIEWBOX = { width: 287.6, height: 61.8 }
export const MARK_WIDTH = 79.4

/** Bubble outline, drawn as a stroke of `BUBBLE_STROKE` with round joins. */
export const BUBBLE_PATH =
  'M64.2 29.4V32.5C64.2 41.9 56.4 50.3 47.7 50.3H31.2L17.7 59V50.3C10.6 50.3 2.8 42.1 2.8 34.8V27C2.8 16.9 12.8 7.9 24.2 7.9H42.7C47 7.9 51.3 9.5 54.9 12.1'
export const BUBBLE_STROKE = 5.2

/** Dark fills of the mark: the slanted end of the bubble and the two dots. */
export const MARK_DARK_PATH =
  'M61.6 25.6L66.8 29.5V29.5H61.6ZM19.1 29.3a5.1 5.1 0 1 0 10.2 0a5.1 5.1 0 1 0 -10.2 0ZM36.4 29.3a5.1 5.1 0 1 0 10.2 0a5.1 5.1 0 1 0 -10.2 0Z'
/** The paper plane, with its fold line. */
export const MARK_GREEN_PATH =
  'M41.8 12.2A1.5 1.5 0 0 1 42.1 9.4L76.7 .2A2 2 0 0 1 79.1 2.8L70.2 27.9A1.4 1.4 0 0 1 68.1 28.5L60.6 22.9L53.9 27.8A.9 .9 0 0 1 52.5 27.1L52.5 19.4A.5 .5 0 0 1 52.7 19L70.8 7.1L51.1 16.7A.5 .5 0 0 1 50.7 16.7Z'

/** Wordmark "up" (dark) and "chatz" (green). */
export const WORD_DARK_PATH =
  'M91.6 15.4H99.8V30.2H91.6ZM111.2 15.4H119.4V42H111.2ZM119.4 30A13.9 12.4 0 0 1 91.6 30L99.8 30A5.7 5.6 0 0 0 111.2 30ZM122.6 15.4H130.8V52.8H122.6ZM122.6 28.6A14.8 13.9 0 1 1 152.2 28.6A14.8 13.9 0 1 1 122.6 28.6ZM130.8 28.4A6.5 7.2 0 1 0 143.8 28.4A6.5 7.2 0 1 0 130.8 28.4Z'
export const WORD_GREEN_PATH =
  'M180.6 36.3A14.9 14.6 0 1 1 180.6 22.1L173.3 25.9A6.4 7.2 0 1 0 172.9 33.2ZM182.6 6.2H190.8V43.2H182.6ZM202.4 28H210.6V43.2H202.4ZM184.2 28A13.2 12 0 0 1 210.6 28L202.4 28A5.8 5.8 0 0 0 190.8 28ZM214 23.5A14 13.3 0 0 1 241.2 28L232.8 28A5.6 7 0 0 0 222.2 24.8ZM232.4 27.8H241V43.2H232.4ZM212.8 34.7A13.6 9.1 0 1 1 240 34.7A13.6 9.1 0 1 1 212.8 34.7ZM221.4 33.9A5.3 3.3 0 1 0 232 33.9A5.3 3.3 0 1 0 221.4 33.9ZM246.4 8H254.6V36.2H261.4V43.2H255A8.6 8.4 0 0 1 246.4 34.8ZM242.6 15.4H261V21.8H242.6ZM264 15.6H287.4V21.8L274.2 36.6H287.4V43.2H263.6V36.6L276.6 21.8H264Z'
