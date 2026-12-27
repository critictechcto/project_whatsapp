import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { server } from '../../../mocks/node'
import { ids, seedTemplates } from '../../../mocks/seed'
import { http } from '../../../mocks/utils'
import { renderDashboard, signIn } from '../../../test/render'
import { storeState } from './mockState'

const storePath = `/app/w/${ids.sharmaSweets}/store`
const FILE_ID = '0b6f4c1e-1d2a-4f3b-9c8d-7e6f5a4b3c2d'

describe('order update templates with a picture header', () => {
  it('asks for the header picture and saves it with the template', async () => {
    // The shipped update maps a utility template that has a picture header.
    const shipped = { ...seedTemplates[0], components: [{ type: 'HEADER', format: 'IMAGE' }, ...seedTemplates[0].components.filter((c) => c.type !== 'HEADER')] }
    server.use(
      http.get('/api/v1/templates/{id}/', ({ params, response }) =>
        params.id === shipped.id ? response(200).json(shipped as never) : undefined,
      ),
      // jsdom's XHR form bodies can't be parsed by MSW, so the upload is answered without reading it.
      http.post('/api/v1/inbox/media/', ({ response }) =>
        response(201).json({ id: FILE_ID, mime_type: 'image/jpeg', file_name: 'parcel.jpg', size: 4, created_at: new Date().toISOString() }),
      ),
    )
    signIn()
    const { user } = renderDashboard(`${storePath}/notifications`)

    const group = await screen.findByRole('group', { name: 'Header file for Shipped' }, { timeout: 10_000 })
    await user.upload(
      within(group).getByLabelText('Header picture: choose a file'),
      new File([new Uint8Array([0xff, 0xd8, 0xff, 0xe0])], 'parcel.jpg', { type: 'image/jpeg' }),
    )
    expect(await within(group).findByText('parcel.jpg')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save templates' }))

    await waitFor(() => expect(storeState(ids.sharmaSweets).settings.notification_header_media).toEqual({ shipped: FILE_ID }))
  })
})
