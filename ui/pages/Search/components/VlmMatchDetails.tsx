import React from 'react'
import { Message, Table } from 'semantic-ui-react'

import { snakecaseToTitlecase } from '../../../shared/utils/stringUtils'

type OntologyClass = {
  id?: string
  label: string
}

type VlmVariant = {
  interpretationStatus?: string
  allelicState?: OntologyClass | null
}

type VlmIndividual = {
  id: string
  sex: string | null
  affectedStatus: string | null
  phenotypes: OntologyClass[]
  progressStatus: string
  disease: OntologyClass | null
  variants: VlmVariant[]
  contactEmail: string | null
}

type VlmCase = {
  id: string
  proband: VlmIndividual
  relatives: VlmIndividual[]
}

const formatStatus = (status?: string | null): string => snakecaseToTitlecase((status || '').toLowerCase())

const formatOntologyClass = (term: OntologyClass | null): string => (
  term ? [term.label, term.id && `(${term.id})`].filter(val => val).join(' ') : ''
)

// nodes can list variants other than the searched one
const getVariant = ({ variants }: VlmIndividual): VlmVariant => (variants.length === 1 ? variants[0] : {})

const HEADERS = [
  'Case', 'Individual', 'Sex', 'Affected', 'Genotype', 'Variant Status', 'Case Status', 'Disease', 'Phenotypes',
  'Contact',
]

const IndividualRow = (
  { caseId, individual, isProband, numIndividuals }:
  { caseId: string, individual: VlmIndividual, isProband: boolean, numIndividuals: number },
) => {
  const { allelicState, interpretationStatus } = getVariant(individual)
  return (
    <Table.Row>
      {isProband && <Table.Cell rowSpan={numIndividuals} content={caseId} />}
      <Table.Cell>
        {isProband ? <b>{individual.id}</b> : individual.id}
        {isProband && ' (proband)'}
      </Table.Cell>
      <Table.Cell content={formatStatus(individual.sex)} />
      <Table.Cell content={formatStatus(individual.affectedStatus)} />
      <Table.Cell content={allelicState?.label} />
      <Table.Cell content={formatStatus(interpretationStatus)} />
      <Table.Cell content={formatStatus(individual.progressStatus)} />
      <Table.Cell content={formatOntologyClass(individual.disease)} />
      <Table.Cell content={individual.phenotypes.map(formatOntologyClass).join(', ')} />
      <Table.Cell>
        {individual.contactEmail && <a href={`mailto:${individual.contactEmail}`}>{individual.contactEmail}</a>}
      </Table.Cell>
    </Table.Row>
  )
}

const VlmMatchDetails = ({ vlmDetails }: { vlmDetails: VlmCase[] }) => (
  vlmDetails.length ? (
    <Table celled compact>
      <Table.Header>
        <Table.Row>
          {HEADERS.map(header => <Table.HeaderCell key={header} content={header} />)}
        </Table.Row>
      </Table.Header>
      <Table.Body>
        {vlmDetails.map(({ id, proband, relatives }, caseIndex) => [proband, ...relatives].map(
          (individual, i) => (
            <IndividualRow
              key={`${caseIndex}-${i}`}
              caseId={id}
              individual={individual}
              isProband={i === 0}
              numIndividuals={relatives.length + 1}
            />
          ),
        ))}
      </Table.Body>
    </Table>
  ) : <Message info content="No match details returned" />
)

export default React.memo(VlmMatchDetails)
