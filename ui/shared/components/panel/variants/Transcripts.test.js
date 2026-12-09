import React from 'react'
import { shallow, mount, configure } from 'enzyme'
import Adapter from '@wojtekmaj/enzyme-adapter-react-17'
import configureStore from 'redux-mock-store'
import { Provider } from 'react-redux'
import Transcripts from './Transcripts'

import {
  STATE1, GENE, VARIANT, MISSENSE_CONSTRAINED_GENE, LOF_CONSTRAINED_GENE, CONSTRAINT_TRANSCRIPTS_BY_ID,
  NON_PREFERRED_TRANSCRIPT_VARIANT, SV_VARIANT_WITH_CONSTRAINED_GENES,
} from '../fixtures'

configure({ adapter: new Adapter() })

test('shallow-render without crashing', () => {
  const store = configureStore()(STATE1)

  shallow(<Transcripts store={store} gene={GENE} variant={VARIANT} />)
})

test('shows constraint labels for every transcript that has constraint scores', () => {
  const store = configureStore()({
    ...STATE1,
    genesById: {
      [MISSENSE_CONSTRAINED_GENE.geneId]: {
        ...MISSENSE_CONSTRAINED_GENE, cnSensitivity: { phi: 0.99 }, sHet: { postMean: 0.5 },
      },
      [LOF_CONSTRAINED_GENE.geneId]: LOF_CONSTRAINED_GENE,
    },
    transcriptsById: CONSTRAINT_TRANSCRIPTS_BY_ID,
    modal: {},
  })
  const mountTranscripts = variant => mount(
    <Provider store={store}>
      <Transcripts variant={variant} />
    </Provider>,
  )
  const labelText = variant => mountTranscripts(variant).text()

  const wrapper = mountTranscripts(NON_PREFERRED_TRANSCRIPT_VARIANT)
  const text = wrapper.text()
  expect(text.match(/MISSENSE CONSTR/g)).toHaveLength(2)
  expect(text.match(/LOF CONSTR/g)).toHaveLength(1)
  const popupText = wrapper.find('Popup').map(popup => mount(<div>{popup.prop('content')}</div>).text()).join(' ')
  expect(popupText).toContain('This transcript ranks 3201 most constrained')
  expect(popupText).toContain('This transcript ranks 1349 most constrained')
  expect(popupText).toContain('This transcript ranks 2225 most constrained')
  expect(popupText).not.toContain('haploinsufficiency')

  const svText = labelText({ ...NON_PREFERRED_TRANSCRIPT_VARIANT, transcripts: SV_VARIANT_WITH_CONSTRAINED_GENES.transcripts })
  expect(svText).not.toContain('CONSTR')
})
