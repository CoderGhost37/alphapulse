import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Added, PageText, SourceDocument } from '../api/documents'
import { renderApp } from '../test/renderApp'

const PARSER = 'pdf-text/1; pypdfium2 5.15.2; PDFium 159.0.8149.0; get_text_bounded (page box); errors=replace'

const IMF: SourceDocument = {
  id: 7,
  publisher: 'International Monetary Fund',
  title: 'World Economic Outlook, October 2026, Chapter 1',
  published_on: null,
  uploaded_at: '2026-11-18T10:00:00+05:30',
  file: {
    name: 'ch1.pdf',
    size_bytes: 1242447,
    sha256: '56935fc42267b24a779f2b3b08886efec3a6ddacf26831ecab3188129ace7c70',
  },
  parse: { id: 11, parser: PARSER, parsed_at: '2026-11-18T10:00:00+05:30', page_count: 3, pages_without_text: 1 },
}
const BUDGET: SourceDocument = {
  id: 8,
  publisher: 'Ministry of Finance',
  title: 'Budget at a Glance 2026-2027',
  published_on: '2026-02-01',
  uploaded_at: '2026-11-18T11:00:00+05:30',
  file: { name: 'bag.pdf', size_bytes: 2744811, sha256: 'c64dde0951fa592b3b3948a4686a610bf902b77f7ada1a8eb3c9a9b2c53b5789' },
  parse: { id: 12, parser: PARSER, parsed_at: '2026-11-18T11:00:00+05:30', page_count: 25, pages_without_text: 2 },
}
const TEXT: Record<number, string> = {
  1: 'Global growth is projected\r\nat 3.1 percent.',
  2: '\r\n',
  3: 'The mani\u0002festation went on.\r\nRange 1-\r\n2 crore.',
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

type Handler = (request: Request) => Response | Promise<Response>

/** A fake api holding these documents, IMF's pages, and handlers for each write. */
function stubApi(documents: SourceDocument[], writes: Record<string, Handler> = {}) {
  const state = { documents, pages: { ...TEXT } as Record<number, string> }
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    const handler = writes[`${request.method} ${url.pathname}`]
    if (handler) return handler(request)
    if (request.method !== 'GET') return new Response('not found', { status: 404 })
    if (url.pathname === '/api/documents') {
      return json({ documents: [...state.documents].reverse(), next_before: null })
    }
    const one = /^\/api\/documents\/(\d+)$/.exec(url.pathname)
    const found = one && state.documents.find((document) => document.id === Number(one[1]))
    if (found) return json(found)
    const page = /^\/api\/document-parses\/(\d+)\/pages\/(\d+)$/.exec(url.pathname)
    if (page) {
      const parseId = Number(page[1])
      const number = Number(page[2])
      const owner = state.documents.find((document) => document.parse.id === parseId)
      const text = parseId === IMF.parse.id ? state.pages[number] : `Page ${number} of document ${owner?.id}.`
      if (owner && text !== undefined && number <= owner.parse.page_count) {
        return json({ parse_id: parseId, document_id: owner.id, number, text } satisfies PageText)
      }
    }
    return json({ detail: 'not found' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  return { state, fetchMock }
}

function sentTo(fetchMock: ReturnType<typeof stubApi>['fetchMock'], method: string, path: string): Request[] {
  return fetchMock.mock.calls
    .map(([request]) => request)
    .filter((request) => request.method === method && new URL(request.url).pathname === path)
}

async function documentCard(title: string) {
  return within(await screen.findByRole('region', { name: title }))
}

function detail(card: Awaited<ReturnType<typeof documentCard>>, term: string) {
  return card.getByText(term, { selector: 'dt' }).nextElementSibling
}

describe('Sources screen', () => {
  it('opens the document and physical page the address names, with its details and exact text', async () => {
    stubApi([IMF, BUDGET])
    renderApp('/sources?document=7&page=3')

    const card = await documentCard(IMF.title)
    expect(await card.findByRole('heading', { name: 'PDF page 3 of 3' })).toBeInTheDocument()
    const text = await card.findByLabelText('Page text')
    expect(text.textContent).toBe('The mani-festation went on.\nRange 1-\n2 crore.')
    expect(within(text).getByTitle('Line-end hyphen joined by PDFium (U+0002 in the stored text)')).toHaveTextContent('-')
    expect(detail(card, 'Published')).toHaveTextContent('Publication date not supplied')
    expect(detail(card, 'Pages')).toHaveTextContent('3, 1 without text')
    expect(detail(card, 'Added')).toHaveTextContent('18 Nov 2026, 10:00 IST')
    expect(detail(card, 'Read by')).toHaveTextContent(PARSER)
    expect(detail(card, 'Read by')).toHaveTextContent('Parse #11, 18 Nov 2026, 10:00 IST')
    expect(detail(card, 'SHA-256')).toHaveTextContent(IMF.file.sha256)
    expect(detail(card, 'File')).toHaveTextContent('ch1.pdf · 12,42,447 bytes')
    expect(card.getByRole('link', { name: 'Download as uploaded (unchanged file)' })).toHaveAttribute(
      'href',
      '/api/documents/7/file',
    )

    const library = within(screen.getByRole('region', { name: 'Documents in the library' }))
    const rows = library.getAllByRole('row').slice(1)
    expect(rows.map((row) => within(row).getAllByRole('cell')[0]?.textContent)).toEqual([BUDGET.title, IMF.title])
    expect(within(rows[0]!).getByText('1 Feb 2026')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('Not supplied')).toBeInTheDocument()
    expect(library.getByRole('button', { name: `Open ${IMF.title}` })).toHaveAttribute('aria-pressed', 'true')
  })

  it('moves between pages through the address and reads each from the document’s parse', async () => {
    const user = userEvent.setup()
    const { fetchMock } = stubApi([IMF])
    const { router } = renderApp('/sources?document=7')
    const card = await documentCard(IMF.title)
    expect(await card.findByLabelText('Page text')).toHaveTextContent('Global growth is projected at 3.1 percent.')

    await user.click(card.getByRole('button', { name: 'Next page' }))
    expect(await card.findByRole('heading', { name: 'PDF page 2 of 3' })).toBeInTheDocument()
    expect(router.state.location.search).toBe('?document=7&page=2')
    await user.selectOptions(card.getByRole('combobox', { name: 'Go to PDF page' }), 'Page 3')
    expect(await card.findByLabelText('Page text')).toHaveTextContent('Range 1-')
    expect(router.state.location.search).toBe('?document=7&page=3')
    expect(card.getByRole('button', { name: 'Next page' })).toBeDisabled()

    const pages = fetchMock.mock.calls.map(([request]) => new URL(request.url).pathname).filter((path) => path.includes('/pages/'))
    expect(pages).toEqual([
      '/api/document-parses/11/pages/1',
      '/api/document-parses/11/pages/2',
      '/api/document-parses/11/pages/3',
    ])
  })

  it('opens a document from the library at its first page', async () => {
    const user = userEvent.setup()
    stubApi([IMF, BUDGET])
    const { router } = renderApp('/sources')

    await user.click(await screen.findByRole('button', { name: `Open ${BUDGET.title}` }))

    const card = await documentCard(BUDGET.title)
    expect(await card.findByRole('heading', { name: 'PDF page 1 of 25' })).toBeInTheDocument()
    expect(await card.findByLabelText('Page text')).toHaveTextContent('Page 1 of document 8.')
    expect(router.state.location.search).toBe('?document=8&page=1')
  })

  it('explains a page with no text without calling it scanned', async () => {
    stubApi([IMF])
    renderApp('/sources?document=7&page=2')

    const card = await documentCard(IMF.title)
    const empty = await card.findByText('No text on this page')
    const explanation = empty.closest('div')!.parentElement!
    expect(explanation).toHaveTextContent("PDFium found no characters inside this page's visible area.")
    expect(explanation).toHaveTextContent('AlphaPulse runs no OCR')
    expect(card.getByRole('region', { name: 'PDF page 2 of 3' }).textContent).not.toMatch(/scan/i)
    expect(card.queryByLabelText('Page text')).not.toBeInTheDocument()
  })

  it('never shows a page that belongs to another document', async () => {
    stubApi([IMF], {
      'GET /api/document-parses/11/pages/1': () =>
        json({ parse_id: 11, document_id: 99, number: 1, text: 'Someone else’s page.' } satisfies PageText),
    })
    renderApp('/sources?document=7&page=1')

    const card = await documentCard(IMF.title)
    expect(await card.findByRole('alert')).toHaveTextContent('This page belongs to another document, so it is not shown.')
    expect(card.queryByText('Someone else’s page.')).not.toBeInTheDocument()
  })

  it('adds a PDF with the details given, as its raw bytes, and opens it', async () => {
    const user = userEvent.setup()
    let sent: Request | undefined
    const { state } = stubApi([IMF], {
      'POST /api/documents': (request) => {
        sent = request
        state.documents = [IMF, BUDGET]
        return json({ outcome: 'added', document: BUDGET } satisfies Added, 201)
      },
    })
    const { router } = renderApp('/sources')
    await screen.findByRole('button', { name: `Open ${IMF.title}` })

    const bytes = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x37])
    await user.upload(screen.getByLabelText('PDF file'), new File([bytes], 'bag.pdf'))
    await user.type(screen.getByLabelText('Publisher'), ' Ministry of Finance ')
    await user.type(screen.getByLabelText('Title'), 'Budget at a Glance 2026-2027')
    await user.click(screen.getByRole('button', { name: 'Add to library' }))

    expect(await screen.findByText('Added “Budget at a Glance 2026-2027”: 25 pages, 2 without text.')).toHaveAttribute(
      'role',
      'status',
    )
    expect(Object.fromEntries(new URL(sent!.url).searchParams)).toEqual({
      file_name: 'bag.pdf',
      publisher: ' Ministry of Finance ',
      title: 'Budget at a Glance 2026-2027',
    })
    expect(sent!.headers.get('content-type')).toBe('application/pdf')
    expect(new Uint8Array(await sent!.arrayBuffer())).toEqual(bytes)
    expect(router.state.location.search).toBe('?document=8&page=1')
    expect(await (await documentCard(BUDGET.title)).findByRole('heading', { name: 'PDF page 1 of 25' })).toBeInTheDocument()
    expect(screen.getByLabelText('Publisher')).toHaveValue('')
  })

  it('sends a publication date only when one is given', async () => {
    const user = userEvent.setup()
    let sent: Request | undefined
    stubApi([], {
      'POST /api/documents': (request) => {
        sent = request
        return json({ outcome: 'added', document: BUDGET } satisfies Added, 201)
      },
    })
    renderApp('/sources')

    await user.upload(await screen.findByLabelText('PDF file'), new File(['%PDF-'], 'bag.pdf'))
    await user.type(screen.getByLabelText('Publisher'), 'Ministry of Finance')
    await user.type(screen.getByLabelText('Title'), 'Budget')
    await user.type(screen.getByLabelText('Publication date (optional)'), '2026-02-01')
    await user.click(screen.getByRole('button', { name: 'Add to library' }))

    await screen.findByRole('status')
    expect(new URL(sent!.url).searchParams.get('published_on')).toBe('2026-02-01')
  })

  it('says when the same file is already in the library and nothing changed', async () => {
    const user = userEvent.setup()
    stubApi([IMF], {
      'POST /api/documents': () => json({ outcome: 'already_in_library', document: IMF } satisfies Added, 200),
    })
    const { router } = renderApp('/sources')

    await user.upload(await screen.findByLabelText('PDF file'), new File(['%PDF-'], 'renamed.pdf'))
    await user.type(screen.getByLabelText('Publisher'), 'Someone')
    await user.type(screen.getByLabelText('Title'), 'Another title')
    await user.click(screen.getByRole('button', { name: 'Add to library' }))

    expect(
      await screen.findByText(
        `This file is already in the library as “${IMF.title}”. Nothing was added, and the details you entered were not used.`,
      ),
    ).toHaveAttribute('role', 'status')
    expect(router.state.location.search).toBe('?document=7&page=1')
  })

  it.each([
    [422, 'The PDF needs a password to open. Upload a copy without one.'],
    [503, 'Another PDF is being read. Try again in a moment.'],
    [413, 'the file is larger than 16,777,216 bytes'],
  ])('shows why the API refused a PDF (%i)', async (status, detail) => {
    const user = userEvent.setup()
    stubApi([], { 'POST /api/documents': () => json({ detail }, status) })
    const { router } = renderApp('/sources')

    await user.upload(await screen.findByLabelText('PDF file'), new File(['%PDF-'], 'locked.pdf'))
    await user.type(screen.getByLabelText('Publisher'), 'IMF')
    await user.type(screen.getByLabelText('Title'), 'WEO')
    await user.click(screen.getByRole('button', { name: 'Add to library' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    expect(router.state.location.search).toBe('')
  })

  it('refuses a file over 16 MiB without sending it', async () => {
    const user = userEvent.setup()
    const { fetchMock } = stubApi([])
    renderApp('/sources')
    const file = new File(['%PDF-'], 'huge.pdf')
    Object.defineProperty(file, 'size', { value: 16 * 1024 * 1024 + 1 })

    await user.upload(await screen.findByLabelText('PDF file'), file)
    await user.type(screen.getByLabelText('Publisher'), 'IMF')
    await user.type(screen.getByLabelText('Title'), 'WEO')
    await user.click(screen.getByRole('button', { name: 'Add to library' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('The file is larger than 16 MiB, the most the library takes.')
    expect(sentTo(fetchMock, 'POST', '/api/documents')).toEqual([])
  })

  it('corrects the details and says the file and pages did not change', async () => {
    const user = userEvent.setup()
    const corrected: SourceDocument = { ...IMF, title: 'WEO, October 2026', published_on: '2026-10-13' }
    let sent: Request | undefined
    const { state } = stubApi([IMF], {
      'PUT /api/documents/7/details': (request) => {
        sent = request
        state.documents = [corrected]
        return json(corrected)
      },
    })
    renderApp('/sources?document=7&page=1')
    const card = await documentCard(IMF.title)

    await user.click(await card.findByRole('button', { name: `Correct details of ${IMF.title}` }))
    const form = within(card.getByRole('form', { name: 'Correct details' }))
    await user.clear(form.getByLabelText('Title'))
    await user.type(form.getByLabelText('Title'), 'WEO, October 2026')
    await user.type(form.getByLabelText('Publication date (optional)'), '2026-10-13')
    await user.click(form.getByRole('button', { name: 'Save details' }))

    const updated = await documentCard('WEO, October 2026')
    expect(await updated.findByRole('status')).toHaveTextContent(
      'Details saved. The file, its pages and its parse did not change.',
    )
    expect(await sent!.json()).toEqual({
      publisher: IMF.publisher,
      title: 'WEO, October 2026',
      published_on: '2026-10-13',
    })
    expect(detail(updated, 'Published')).toHaveTextContent('13 Oct 2026')
    expect(detail(updated, 'SHA-256')).toHaveTextContent(IMF.file.sha256)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Open WEO, October 2026' })).toBeInTheDocument(),
    )
  })

  it('says a correction to the same details changed nothing', async () => {
    const user = userEvent.setup()
    stubApi([IMF], { 'PUT /api/documents/7/details': () => json(IMF) })
    renderApp('/sources?document=7&page=1')
    const card = await documentCard(IMF.title)

    await user.click(await card.findByRole('button', { name: `Correct details of ${IMF.title}` }))
    await user.click(card.getByRole('button', { name: 'Save details' }))

    expect(await card.findByRole('status')).toHaveTextContent('Nothing changed.')
  })

  it('pages back through an older part of the library', async () => {
    const user = userEvent.setup()
    const { fetchMock } = stubApi([], {
      'GET /api/documents': (request) =>
        new URL(request.url).searchParams.has('before')
          ? json({ documents: [IMF], next_before: null })
          : json({ documents: [BUDGET], next_before: BUDGET.id }),
    })
    renderApp('/sources')

    await user.click(await screen.findByRole('button', { name: 'Show older documents' }))

    expect(await screen.findByRole('button', { name: `Open ${IMF.title}` })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show older documents' })).not.toBeInTheDocument()
    const [, older] = sentTo(fetchMock, 'GET', '/api/documents')
    expect(Object.fromEntries(new URL(older!.url).searchParams)).toEqual({ limit: '50', before: '8' })
  })
})
