import React from 'react'
import { shallow, mount, configure } from 'enzyme'
import Adapter from '@wojtekmaj/enzyme-adapter-react-17'
import configureStore from 'redux-mock-store'
import { Provider } from 'react-redux'
import VariantGenes, { GeneDetails, VariantGene } from './VariantGene'
import { BehindModalPopup } from '../../PopupWithModal'

import {
  STATE1, GENE, VARIANT, MISSENSE_CONSTRAINED_GENE, LOF_CONSTRAINED_GENE, CONSTRAINT_TRANSCRIPTS_BY_ID,
  NON_PREFERRED_TRANSCRIPT_VARIANT, SV_VARIANT_WITH_CONSTRAINED_GENES,
} from '../fixtures'

configure({ adapter: new Adapter() })

const GENE_CONSTRAINT_LINK = 'a[href="https://gnomad.broadinstitute.org/help/constraint"]'

const MISSENSE_CONSTRAINTS = CONSTRAINT_TRANSCRIPTS_BY_ID.ENST00000641515.constraints
const LOF_CONSTRAINTS = CONSTRAINT_TRANSCRIPTS_BY_ID.ENST00000620225.constraints

const renderedText = constraints => mount(
  <GeneDetails gene={LOF_CONSTRAINED_GENE} constraints={constraints} compact />,
).text().replace(/\s+/g, ' ')

const badgeText = constraints => mount(<GeneDetails gene={LOF_CONSTRAINED_GENE} constraints={constraints} />).text()

test('shallow-render without crashing', () => {
  const store = configureStore()(STATE1)

  shallow(<VariantGenes store={store} gene={GENE} variant={VARIANT} />)
})

test('missense constraint details show the transcript rank, z-score and constraint help', () => {
  const wrapper = mount(<GeneDetails gene={MISSENSE_CONSTRAINED_GENE} constraints={MISSENSE_CONSTRAINTS} compact />)

  expect(wrapper.text().replace(/\s+/g, ' ')).toContain(
    'This transcript ranks as the 1,349th most constrained against missense variation among the 20,076 genes evaluated in gnomAD v4.1.2 (Z-score: 4.137).',
  )
  expect(wrapper.find('a[href="https://pmc.ncbi.nlm.nih.gov/articles/PMC4222185/"]').text()).toEqual('Samocha et al., 2014')
  expect(wrapper.find(GENE_CONSTRAINT_LINK).text()).toEqual('Gene Constraint')
})

test('LoF constraint details show for a louef under the gnomAD v4 cutoff of 0.45', () => {
  const wrapper = mount(<GeneDetails gene={LOF_CONSTRAINED_GENE} constraints={LOF_CONSTRAINTS} compact />)

  expect(wrapper.text().replace(/\s+/g, ' ')).toContain(
    'This transcript ranks as the 2,225th most constrained against loss-of-function (LoF) mutations by LOEUF among the 20,076 genes evaluated in gnomAD v4.1.2 (LOEUF: 0.3995; pLI: 0.9995) [Karczewski et al., 2020].',
  )
  expect(wrapper.find('a[href="https://pubmed.ncbi.nlm.nih.gov/32461654/"]').text().trim()).toEqual('Karczewski et al., 2020')
  expect(wrapper.find(GENE_CONSTRAINT_LINK).text()).toEqual('Gene Constraint')
  expect(renderedText({ ...LOF_CONSTRAINTS, pli: 0 })).toContain('(LOEUF: 0.3995) [Karczewski et al., 2020].')

  expect(renderedText({ ...LOF_CONSTRAINTS, louef: 0.449 })).toContain('by LOEUF')
  expect(badgeText({ ...LOF_CONSTRAINTS, louef: 0.449 })).toContain('LOF CONSTR')
  expect(renderedText({ ...LOF_CONSTRAINTS, louef: 0.45 })).not.toContain('Loss of Function Constraint')
  expect(badgeText({ ...LOF_CONSTRAINTS, louef: 0.45 })).not.toContain('LOF CONSTR')
  expect(renderedText({ ...LOF_CONSTRAINTS, louef: 0.5, pli: 0.9999 })).not.toContain('Loss of Function Constraint')
  expect(badgeText({ ...LOF_CONSTRAINTS, louef: 0.5, pli: 0.9999 })).not.toContain('LOF CONSTR')
  expect(renderedText(MISSENSE_CONSTRAINTS)).not.toContain('Loss of Function Constraint')
  expect(badgeText({ ...LOF_CONSTRAINTS, louef: null })).not.toContain('LOF CONSTR')
  expect(badgeText()).not.toContain('CONSTR')
})

test('variant rows show constraints only for the main gene, from its main transcript', () => {
  const store = configureStore()({
    ...STATE1,
    genesById: {
      [MISSENSE_CONSTRAINED_GENE.geneId]: MISSENSE_CONSTRAINED_GENE,
      [LOF_CONSTRAINED_GENE.geneId]: LOF_CONSTRAINED_GENE,
    },
    transcriptsById: CONSTRAINT_TRANSCRIPTS_BY_ID,
    modal: {},
  })
  const missenseGeneId = MISSENSE_CONSTRAINED_GENE.geneId
  const detailsText = (variant, geneId = missenseGeneId) => mount(mount(
    <Provider store={store}>
      <VariantGene geneId={geneId} variant={variant} compact />
    </Provider>,
  ).find(BehindModalPopup).prop('content')).text().replace(/\s+/g, ' ')
  const mainGeneBadges = mount(
    <Provider store={store}>
      <VariantGene geneId={missenseGeneId} variant={NON_PREFERRED_TRANSCRIPT_VARIANT} compact showInlineDetails />
    </Provider>,
  ).text()

  const missenseText = detailsText(NON_PREFERRED_TRANSCRIPT_VARIANT)
  expect(missenseText).toContain(
    'This transcript ranks as the 3,201st most constrained against missense variation among the 20,076 genes evaluated in gnomAD v4.1.2 (Z-score: 3.500).',
  )
  expect(missenseText).not.toContain('Loss of Function Constraint')
  expect(mainGeneBadges).toContain('MISSENSE CONSTR')
  expect(mainGeneBadges).not.toContain('LOF CONSTR')

  const selectedText = detailsText({ ...NON_PREFERRED_TRANSCRIPT_VARIANT, selectedMainTranscriptId: 'ENST00000641515' })
  expect(selectedText).toContain('This transcript ranks as the 1,349th most constrained')
  expect(selectedText).not.toContain('3,201st')

  const noEntryVariant = {
    ...NON_PREFERRED_TRANSCRIPT_VARIANT,
    mainTranscriptId: 'ENST00000999999',
    transcripts: { [missenseGeneId]: [{ geneId: missenseGeneId, transcriptId: 'ENST00000999999' }] },
  }
  expect(detailsText(noEntryVariant)).toEqual('')

  expect(detailsText(NON_PREFERRED_TRANSCRIPT_VARIANT, LOF_CONSTRAINED_GENE.geneId)).toContain(
    'This transcript ranks as the 2,225th most constrained against loss-of-function',
  )

  const genesText = mount(
    <Provider store={store}>
      <VariantGenes variant={NON_PREFERRED_TRANSCRIPT_VARIANT} mainGeneId={missenseGeneId} />
    </Provider>,
  ).text()
  expect(genesText).toContain('PCGF2')
  expect(genesText).not.toContain('CONSTR')

  const genePopupText = mount(
    <Provider store={store}>
      <VariantGenes variant={NON_PREFERRED_TRANSCRIPT_VARIANT} mainGeneId={missenseGeneId} showMainGene />
    </Provider>,
  ).find(BehindModalPopup).map(popup => mount(<div>{popup.prop('content')}</div>).text()).join(' ').replace(/\s+/g, ' ')
  expect(genePopupText.match(/This transcript ranks/g)).toHaveLength(1)
  expect(genePopupText).toContain('This transcript ranks as the 3,201st most constrained against missense variation')
})

test('structural variant rows show the main gene\'s MANE Select, else canonical, transcript constraints', () => {
  const store = configureStore()({
    ...STATE1,
    genesById: {
      [MISSENSE_CONSTRAINED_GENE.geneId]: MISSENSE_CONSTRAINED_GENE,
      [LOF_CONSTRAINED_GENE.geneId]: LOF_CONSTRAINED_GENE,
    },
    transcriptsById: CONSTRAINT_TRANSCRIPTS_BY_ID,
    modal: {},
  })
  const svText = geneId => mount(mount(
    <Provider store={store}>
      <VariantGene geneId={geneId} variant={SV_VARIANT_WITH_CONSTRAINED_GENES} compact />
    </Provider>,
  ).find(BehindModalPopup).prop('content')).text().replace(/\s+/g, ' ')

  const missenseText = svText(MISSENSE_CONSTRAINED_GENE.geneId)
  expect(missenseText).toContain(
    'This transcript ranks as the 1,349th most constrained against missense variation among the 20,076 genes evaluated in gnomAD v4.1.2 (Z-score: 4.137).',
  )
  expect(missenseText).not.toContain('813th')
  expect(svText(LOF_CONSTRAINED_GENE.geneId)).toContain(
    'This transcript ranks as the 2,225th most constrained against loss-of-function',
  )

  const genesText = mount(
    <Provider store={store}>
      <VariantGenes variant={SV_VARIANT_WITH_CONSTRAINED_GENES} />
    </Provider>,
  ).text()
  expect(genesText).toContain('PCGF2')
  expect(genesText).not.toContain('CONSTR')
})

test('a single gene structural variant row shows that gene\'s MANE Select transcript constraints', () => {
  const store = configureStore()({
    ...STATE1,
    genesById: { [LOF_CONSTRAINED_GENE.geneId]: LOF_CONSTRAINED_GENE },
    transcriptsById: CONSTRAINT_TRANSCRIPTS_BY_ID,
    modal: {},
  })
  const variant = {
    variantId: 'batch_123_DUP',
    svType: 'DUP',
    familyGuids: [],
    transcripts: { [LOF_CONSTRAINED_GENE.geneId]: [{ geneId: LOF_CONSTRAINED_GENE.geneId, majorConsequence: 'LOF' }] },
  }

  const genesText = mount(
    <Provider store={store}>
      <VariantGenes variant={variant} />
    </Provider>,
  ).text()
  expect(genesText).toContain('PCGF2')
  expect(genesText).toContain('LOF CONSTR')
})
