import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { WhatsAppMessagePreview } from './WhatsAppMessagePreview'

const body = 'Hi Kabir, our Diwali gift boxes are here.'

describe('WhatsAppMessagePreview media headers', () => {
  it('shows the chosen picture', () => {
    render(<WhatsAppMessagePreview message={{ body, header: { format: 'IMAGE', mediaUrl: 'blob:hamper', fileName: 'diwali-hamper.jpg' } }} />)

    expect(screen.getByRole('img', { name: 'Header picture: diwali-hamper.jpg' })).toHaveAttribute('src', 'blob:hamper')
  })

  it('shows a plain placeholder, without a file name, until a picture is chosen or loaded', () => {
    const { container } = render(<WhatsAppMessagePreview message={{ body, header: { format: 'IMAGE', fileName: 'diwali-hamper.jpg', loading: true } }} />)

    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(screen.queryByText('diwali-hamper.jpg')).not.toBeInTheDocument()
    expect(container.querySelector('.animate-pulse')).not.toBeNull()
  })

  it('shows a video as a frame with a play button, the file name and size', () => {
    render(<WhatsAppMessagePreview message={{ body, header: { format: 'VIDEO', fileName: 'gift-box-unboxing.mp4', fileSize: 3_145_728 } }} />)

    const video = screen.getByRole('img', { name: 'Header video: gift-box-unboxing.mp4' })
    expect(video).toHaveTextContent('gift-box-unboxing.mp4')
    expect(video).toHaveTextContent('3 MB')
  })

  it('shows a video frame before a file is chosen', () => {
    render(<WhatsAppMessagePreview message={{ body, header: { format: 'VIDEO' } }} />)

    expect(screen.getByRole('img', { name: 'Header video' })).toBeInTheDocument()
  })

  it('shows a document as a card with its name, type and size', () => {
    render(<WhatsAppMessagePreview message={{ body, header: { format: 'DOCUMENT', fileName: 'diwali-price-list.pdf', fileSize: 248_320 } }} />)

    const card = screen.getByRole('img', { name: 'Header document: diwali-price-list.pdf' })
    expect(card).toHaveTextContent('diwali-price-list.pdf')
    expect(card).toHaveTextContent('PDF · 243 KB')
  })

  it('shows a document card before a file is chosen', () => {
    render(<WhatsAppMessagePreview message={{ body, header: { format: 'DOCUMENT' } }} />)

    const card = screen.getByRole('img', { name: 'Header document' })
    expect(card).toHaveTextContent('Document')
    expect(card).toHaveTextContent('PDF')
  })
})
