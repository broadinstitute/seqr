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
  const store = configureStore([thunk])({ ...STATE, meta: { vlmEnabled: true } })

  const wrapper = mount(
    <Provider store={store}>
      <MemoryRouter initialEntries={[`/variant_lookup?${query}`]}>
        <Route path="/variant_lookup/:gene?" component={VariantLookup} />
      </MemoryRouter>
    </Provider>,
  )
  await flushAll()
  wrapper.update()

  expect(fetch.mock.calls.map(call => call[0])).toEqual([`/api/vlm_lookup?${query}`, `/api/variant_lookup?${query}`])
  expect(wrapper.find('VlmNodeRows').map(node => node.children().length)).toEqual([2, 1, 1])
  expect(wrapper.find('VlmNodeRows').find('TableHeaderCell')).toHaveLength(0)
  const statuses = () => wrapper.find('VlmDetailsStatus').map(status => status.text())
  expect(statuses()).toEqual(['Not loaded', 'Not loaded', 'Not loaded'])

  mockFetchResponse({ vlmDetails: VLM_DETAILS })
  mockFetchResponse({ error: 'Unable to load VLM match details from Node 2' }, { ok: false })
  mockFetchResponse({ vlmDetails: [] })
  const toggles = wrapper.find('Icon').filterWhere(icon => icon.prop('name') === 'dropdown')
  expect(toggles).toHaveLength(3)
  toggles.forEach(toggle => toggle.simulate('click'))
  wrapper.update()
  expect(wrapper.find('VlmDetailsStatus').find('Loader')).toHaveLength(3)
  await flushAll()
  wrapper.update()
  expect(statuses()).toEqual(['3 cases', 'Failed', 'No cases'])

  expect(fetch.mock.calls.map(call => call[0]).slice(2)).toEqual([
    `/api/vlm_lookup/Node%201/details?${query}`, `/api/vlm_lookup/Node%202/details?${query}`,
    `/api/vlm_lookup/Node%203/details?${query}`,
  ])
  const detailCells = wrapper.find('VlmNodeRows').map(node => node.children().last().find('TableCell').first())
  expect(detailCells.map(cell => cell.prop('colSpan'))).toEqual([3, 3, 3])
  const details = detailCells[0]
  expect(details.find('TableHeaderCell').map(cell => cell.text())).toEqual([
    'Case', 'Individual', 'Sex', 'Affected', 'Zygosity', 'Variant Status', 'Case Status', 'Disease', 'Phenotypes',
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
  // codes link to their ontology only when the node sends a web address for it
  expect(rows.at(0).find('a').map(link => [link.text(), link.prop('href'), link.prop('title')])).toEqual([
    ['heterozygous', 'http://purl.obolibrary.org/obo/GENO_0000135', 'GENO:0000135, GENO ontology, version 2026-02-02'],
    [
      'HP:0002011', 'http://purl.obolibrary.org/obo/HP_0002011',
      'HP:0002011, Human Phenotype Ontology, version 2026-02-16',
    ],
    [
      'HP:0011675', 'http://purl.obolibrary.org/obo/HP_0011675',
      'HP:0011675, Human Phenotype Ontology, version 2026-02-16',
    ],
    ['vlm@node1.org', 'mailto:vlm@node1.org', undefined],
  ])
  const infoText = index => mount(<div>{rows.at(index).find('Popup').prop('content')}</div>).find('ListItem').map(
    item => item.text(),
  )
  expect(rows.map(row => row.find('Popup').length)).toEqual([1, 0, 1, 0])
  expect(infoText(0)).toEqual(['Paternal ID: I_0_1'])
  expect(infoText(2)).toEqual([
    'Interpretation: Solved, Epilepsy', 'Variant: Causative', 'Interpretation: In Progress', 'Variant: Candidate',
  ])
  expect(rowText(2)).toEqual([
    '1001', 'subject_2001 (proband)', 'Female', '', '', '', 'SolvedIn Progress', 'Epilepsy',
    'Seizure (HP:0001250), Hypotonia (HP:0001252) (excluded)', '',
  ])
  expect(rowText(3)).toEqual(['1002', 'subject_2002 (proband)', '', '', '', 'Causative', 'Solved', '', '', ''])
  expect(detailCells[1].text()).toBe('Unable to load VLM match details from Node 2')
  expect(detailCells[2].text()).toBe('No match details returned')

  // sorts by the proband and keeps relatives with their case
  const node1 = () => wrapper.find('VlmNodeRows').at(0)
  const sortBy = (header) => {
    node1().find('TableHeaderCell').filterWhere(cell => cell.text() === header).simulate('click')
    wrapper.update()
    return node1().find('TableBody').find('TableRow').map(
      row => row.find('TableCell').map(cell => cell.text()).find(text => /^(I_|subject_)/.test(text) && text !== 'I_0_0'),
    )
  }
  const CASE_1 = ['I_0_0 (proband)', 'I_0_1']
  const CASE_2 = 'subject_2001 (proband)'
  const CASE_3 = 'subject_2002 (proband)'
  expect(sortBy('Case')).toEqual([CASE_2, CASE_3, ...CASE_1])
  expect(sortBy('Case')).toEqual([...CASE_1, CASE_3, CASE_2])
  expect(sortBy('Disease')).toEqual([CASE_2, ...CASE_1, CASE_3])
  expect(sortBy('Variant Status')).toEqual([...CASE_1, CASE_3, CASE_2])
  const sortedHeaders = node1().find('TableHeaderCell').filterWhere(cell => cell.prop('sorted'))
  expect(sortedHeaders.map(cell => [cell.text(), cell.prop('sorted')])).toEqual([['Variant Status', 'ascending']])

  const toggleNode = (index) => {
    wrapper.find('Icon').filterWhere(icon => icon.prop('name') === 'dropdown').at(index).simulate('click')
    wrapper.update()
  }
  toggleNode(0)
  expect(wrapper.find('VlmNodeRows').map(node => node.children().length)).toEqual([2, 2, 2])
  toggleNode(0)
  expect(wrapper.find('VlmNodeRows').at(0).find('TableHeaderCell')).toHaveLength(10)
  expect(fetch.mock.calls).toHaveLength(5)

  // reopening a node which failed to load tries again
  mockFetchResponse({ vlmDetails: [VLM_DETAILS[1]] })
  toggleNode(1)
  toggleNode(1)
  await flushAll()
  wrapper.update()
  expect(fetch.mock.calls).toHaveLength(6)
  expect(statuses()).toEqual(['3 cases', '1 case', 'No cases'])
})

test('looks up high quality variants only', async () => {
  const { wrapper } = await renderLookupWithOpenContactEmail()

  const toggles = wrapper.find('InlineToggle')
  expect(toggles.map(toggle => toggle.text().trim())).toEqual(
    ['Homozygotes Only', 'Affected Only', 'High Quality Only'],
  )

  toggles.last().find('input').simulate('change', { target: { checked: true } })
  wrapper.find('form').simulate('submit')
  await flushAll()

  expect(getLastFetchUrl()).toEqual(
    `/api/variant_lookup?genomeVersion=37&highQualityOnly=true&variantId=${VARIANT.variantId}`,
  )
})
