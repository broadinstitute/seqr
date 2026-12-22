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

import { STATE } from './fixtures'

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
