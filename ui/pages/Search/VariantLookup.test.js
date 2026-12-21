import React from 'react'
import { mount, configure } from 'enzyme'
import Adapter from '@wojtekmaj/enzyme-adapter-react-17'
import configureStore from 'redux-mock-store'
import thunk from 'redux-thunk'
import { Provider } from 'react-redux'
import { MemoryRouter, Route } from 'react-router-dom'

import { VARIANT } from 'shared/components/panel/fixtures'
import { mockFetchResponse, flushAll, getLastFetchUrl, getLastFetchBody } from 'shared/utils/testHelpers'
import VariantLookup from './VariantLookup'

import { STATE, VLM_DETAILS } from './fixtures'

jest.mock('shared/components/panel/variants/Variants', () => {
  const { Grid } = jest.requireActual('semantic-ui-react')
  return {
    __esModule: true,
    default: () => null,
    Variant: ({ variant }) => <Grid.Row>{variant.variantId}</Grid.Row>,
    StyledVariantRow: Grid.Row,
  }
})

jest.mock('shared/components/panel/variants/VariantIndividuals', () => ({
  FamilyVariantIndividuals: ({ familyGuid }) => familyGuid,
}))

configure({ adapter: new Adapter() })

const EXTERNAL_FAMILY_GUID = 'F000099_external'
const CONTACT_EMAIL = 'vlm_contact@test.org'
const CONTACT_MODAL_ID = `contactEmail-${CONTACT_EMAIL}`

const renderLookupWithOpenContactEmail = async (variantUpdates = {}) => {
  const store = configureStore([thunk])({
    ...STATE,
    individualsByGuid: {
      ...STATE.individualsByGuid,
      I000099_external: {
        individualGuid: 'I000099_external', familyGuid: EXTERNAL_FAMILY_GUID, vlmContactEmail: CONTACT_EMAIL,
      },
    },
    mmeSubmissionsByGuid: {},
    modal: { [CONTACT_MODAL_ID]: { open: true } },
  })
  mockFetchResponse({
    variantsById: { [VARIANT.variantId]: { ...VARIANT, lookupFamilyGuids: [EXTERNAL_FAMILY_GUID], ...variantUpdates } },
  })
  const wrapper = mount(
    <Provider store={store}>
      <MemoryRouter initialEntries={[`/variant_lookup?variantId=${VARIANT.variantId}&genomeVersion=37`]}>
        <Route path="/variant_lookup/:gene?" component={VariantLookup} />
      </MemoryRouter>
    </Provider>,
  )
  await flushAll()
  wrapper.update()
  return { store, wrapper }
}

const getEmailForm = wrapper => wrapper.find('form').filterWhere(n => n.find('textarea').exists())

const clickModalButton = (wrapper, text) => wrapper.find('ModalContent').find('button').filterWhere(
  n => n.text() === text,
).simulate('click')

test('renders the confirm text instead of the contact email form', async () => {
  const { wrapper } = await renderLookupWithOpenContactEmail()

  const modalText = wrapper.find('ModalContent').text()
  expect(modalText).toContain('Contacting a Data Owner')
  expect(modalText).toContain('Please avoid contacting data owners about variants with benign characteristics.')
  expect(modalText).toContain(
    'By proceeding, you confirm that you have reviewed the available variant-level information.',
  )
  expect(getEmailForm(wrapper).exists()).toBe(false)
})

test('closes the contact email when the confirm is cancelled', async () => {
  const { store, wrapper } = await renderLookupWithOpenContactEmail()

  clickModalButton(wrapper, 'Cancel')

  expect(store.getActions()).toContainEqual(expect.objectContaining({
    updatesById: { [CONTACT_MODAL_ID]: { open: false, confirming: false, confirmOnClose: null } },
  }))
})

test('sends a variant lookup contact email after the confirm', async () => {
  const { wrapper } = await renderLookupWithOpenContactEmail()

  clickModalButton(wrapper, 'Proceed')
  wrapper.update()

  expect(wrapper.find('ModalContent').text()).not.toContain('Contacting a Data Owner')
  expect(getEmailForm(wrapper).find('button[type="submit"]').text()).toEqual('Send')
  expect(getLastFetchUrl()).toMatch(/^\/api\/variant_lookup/)

  getEmailForm(wrapper).find('input[name="subject"]').simulate('change', { target: { value: 'Edited subject' } })
  getEmailForm(wrapper).simulate('submit')
  await flushAll()

  expect(getLastFetchUrl()).toEqual('/api/send_vlm_email')
  expect(getLastFetchBody()).toEqual({
    to: CONTACT_EMAIL,
    subject: 'Edited subject',
    body: expect.stringContaining('Dear researcher,\n\nWe are interested in learning more about your 1 cases in seqr'),
  })
})

test('renders the genome version for opted out lookup families', async () => {
  const { wrapper } = await renderLookupWithOpenContactEmail({
    lookupFamilyGuids: ['F0_opted_out', 'F1_opted_out'], liftedFamilyGuids: ['F1_opted_out'],
  })

  expect(wrapper.find('LookupFamilyLayout').map(row => row.find('Label').first().text())).toEqual(['GRCh37', 'GRCh38'])
})

test('shows VLM match details', async () => {
  const query = 'genomeVersion=38&variantId=1-10439-C-A'
  mockFetchResponse({
    vlmMatches: {
      'Node 1': {
        'Test Node': { url: 'https://node1.com/variant_lookup', counts: { Heterozygous: 23, Homozygous: 7 } },
        'Test SecondaryDB': { url: 'https://node1.com/secondarydb', counts: { Heterozygous: 2, Homozygous: 0 } },
      },
      'Node 2': { Node2: { url: 'mailto:vlm@node2.org', counts: { Heterozygous: 0, Homozygous: 1 } } },
      'Node 3': { Node3: { url: 'https://node3.com', counts: { Heterozygous: 1, Homozygous: 0 } } },
    },
  })
  mockFetchResponse()
  mockFetchResponse({ vlmDetails: VLM_DETAILS })
  mockFetchResponse({ error: 'Unable to load VLM match details from Node 2' }, { ok: false })
  mockFetchResponse({ vlmDetails: [] })
  const store = configureStore([thunk])({
    ...STATE,
    meta: { vlmEnabled: true },
    modal: {
      'vlmDetails-Node 1': { open: true }, 'vlmDetails-Node 2': { open: true }, 'vlmDetails-Node 3': { open: true },
    },
  })

  const wrapper = mount(
    <Provider store={store}>
      <MemoryRouter initialEntries={[`/variant_lookup?${query}`]}>
        <Route path="/variant_lookup/:gene?" component={VariantLookup} />
      </MemoryRouter>
    </Provider>,
  )
  await flushAll()
  wrapper.update()

  expect(fetch.mock.calls.map(call => call[0])).toEqual([
    `/api/vlm_lookup?${query}`, `/api/variant_lookup?${query}`, `/api/vlm_lookup/Node%201/details?${query}`,
    `/api/vlm_lookup/Node%202/details?${query}`, `/api/vlm_lookup/Node%203/details?${query}`,
  ])
  expect(wrapper.find('ModalHeader').map(header => header.text())).toEqual([
    'Node 1 Match Details', 'Node 2 Match Details', 'Node 3 Match Details',
  ])
  const details = wrapper.find('ModalContent').at(0)
  expect(details.find('TableHeaderCell').map(cell => cell.text())).toEqual([
    'Case', 'Individual', 'Sex', 'Affected', 'Genotype', 'Variant Status', 'Case Status', 'Disease', 'Phenotypes',
    'Contact',
  ])
  const rows = details.find('TableBody').find('TableRow')
  expect(rows).toHaveLength(4)
  const rowText = index => rows.at(index).find('TableCell').map(cell => cell.text())
  expect(rowText(0)).toEqual([
    'I_0_0', 'I_0_0 (proband)', 'Female', 'Affected', 'heterozygous', 'Candidate', 'Solved',
    'mitochondrial disease (MONDO:0044970)',
    'Morphological central nervous system abnormality (HP:0002011), Arrhythmia (HP:0011675)', 'vlm@node1.org',
  ])
  expect(rows.at(0).find('TableCell').at(0).prop('rowSpan')).toBe(2)
  expect(rowText(1)).toEqual([
    'I_0_1', 'Male', 'Unaffected', 'heterozygous', 'Unknown Status', 'Unknown Progress', '', '', 'vlm@node1.org',
  ])
  expect(details.find('a').at(0).prop('href')).toBe('mailto:vlm@node1.org')
  expect(rowText(2)).toEqual([
    '1001', 'subject_2001 (proband)', 'Female', '', '', '', 'Solved', 'Epilepsy', 'Seizure (HP:0001250)', '',
  ])
  expect(rowText(3)).toEqual(['1002', 'subject_2002 (proband)', '', '', '', 'Causative', 'Solved', '', '', ''])
  expect(wrapper.find('ModalContent').at(1).text()).toBe('Unable to load VLM match details from Node 2')
  expect(wrapper.find('ModalContent').at(2).text()).toBe('No match details returned')

  const detailButtons = wrapper.find('Button').filterWhere(button => button.prop('content') === 'Details')
  expect(detailButtons).toHaveLength(3)
  detailButtons.at(0).simulate('click')
  expect(store.getActions()).toContainEqual(expect.objectContaining({
    updatesById: { 'vlmDetails-Node 1': { open: true } },
  }))
})
