import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MediaUploadField } from '../MediaUploadField'
import { HEADER_IMAGE_RATIO, HEADER_IMAGE_TIP, headerImageShapeNote } from './headerImage'
import { WhatsAppMessagePreview } from './WhatsAppMessagePreview'

describe('header picture shape', () => {
  it('recommends a wide 1.91:1 picture, hedged', () => {
    expect(HEADER_IMAGE_RATIO).toBe(1.91)
    expect(HEADER_IMAGE_TIP).toContain('1.91:1')
    expect(HEADER_IMAGE_TIP).toContain('may crop')
  })

  it('notes square and tall pictures only', () => {
    expect(headerImageShapeNote({ width: 1200, height: 628 })).toBeNull()
    expect(headerImageShapeNote({ width: 1600, height: 1200 })).toBeNull() // 4:3 is wide enough
    expect(headerImageShapeNote({ width: 1000, height: 1000 })).toMatch(/^This picture is square/)
    expect(headerImageShapeNote({ width: 900, height: 1600 })).toMatch(/^This picture is taller than it is wide/)
    expect(headerImageShapeNote({ width: 0, height: 0 })).toBeNull()
  })

  it('crops the preview picture to the recommended ratio', () => {
    render(<WhatsAppMessagePreview message={{ body: 'Hi', header: { format: 'IMAGE', mediaUrl: 'blob:x', fileName: 'a.jpg' } }} />)

    expect(screen.getByRole('img', { name: 'Header picture: a.jpg' }).className).toContain('aspect-[1.91/1]')
  })
})

function Field({ previewUrl }: { previewUrl: string }) {
  return (
    <MediaUploadField
      label="Header picture"
      accept="image/jpeg,image/png"
      kind="image"
      hint={HEADER_IMAGE_TIP}
      current={{ name: 'hamper.jpg', size: 1000, previewUrl }}
      upload={async () => null}
      onUploaded={() => {}}
      onRemove={() => {}}
      describeError={() => 'Failed'}
      imageNote={headerImageShapeNote}
    />
  )
}

/** Loads the field's thumbnail as if the picture were `width` × `height`. */
function loadThumbnail(width: number, height: number) {
  const image = screen.getByRole('img', { name: 'Preview of hamper.jpg' })
  Object.defineProperty(image, 'naturalWidth', { configurable: true, value: width })
  Object.defineProperty(image, 'naturalHeight', { configurable: true, value: height })
  fireEvent.load(image)
}

describe('upload field shape note', () => {
  it('shows the tip, and a gentle note once a square picture loads, without blocking', () => {
    render(<Field previewUrl="blob:square" />)
    expect(screen.getByText(HEADER_IMAGE_TIP)).toBeInTheDocument()
    expect(screen.queryByText(/WhatsApp may cut off/)).not.toBeInTheDocument()

    loadThumbnail(1000, 1000)

    expect(screen.getByText(/This picture is square, so WhatsApp may cut off its top and bottom/)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove' })).toBeEnabled()
  })

  it('shows no note for a wide picture, and drops a note when the picture changes', () => {
    const view = render(<Field previewUrl="blob:tall" />)
    loadThumbnail(900, 1600)
    expect(screen.getByText(/taller than it is wide/)).toBeInTheDocument()

    view.rerender(<Field previewUrl="blob:wide" />)
    expect(screen.queryByText(/WhatsApp may cut off/)).not.toBeInTheDocument()
    loadThumbnail(1200, 628)
    expect(screen.queryByText(/WhatsApp may cut off/)).not.toBeInTheDocument()
  })
})
