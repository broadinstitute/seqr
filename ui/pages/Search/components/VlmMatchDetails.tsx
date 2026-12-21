import React from 'react'
import styled from 'styled-components'
import { Label, Message, SemanticCOLORS, Table } from 'semantic-ui-react'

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

const STATUS_COLORS: { [status: string]: SemanticCOLORS } = {
  SOLVED: 'green',
  IN_PROGRESS: 'orange',
  UNSOLVED: 'grey',
  COMPLETED: 'teal',
  CAUSATIVE: 'green',
  CONTRIBUTORY: 'teal',
  CANDIDATE: 'blue',
  REJECTED: 'grey',
}

const StatusLabel = ({ status }: { status?: string | null }) => (
  status ? (
    <Label size="small" color={STATUS_COLORS[status]} basic={!STATUS_COLORS[status]} content={formatStatus(status)} />
  ) : null
)

const formatOntologyClass = (term: OntologyClass | null): string => (
  term ? [term.label, term.id && `(${term.id})`].filter(val => val).join(' ') : ''
)

// nodes can list variants other than the searched one
const getVariant = ({ variants }: VlmIndividual): VlmVariant => (variants.length === 1 ? variants[0] : {})

const HEADERS = [
  'Case', 'Individual', 'Sex', 'Affected', 'Genotype', 'Variant Status', 'Case Status', 'Disease', 'Phenotypes',
  'Contact',
]

const CasesTable = styled(Table)`
  &&& tbody td {
    border-top: 1px solid rgba(34, 36, 38, 0.25);
  }

  &&& tbody tr.case td {
    border-top: 2px solid rgba(34, 36, 38, 0.5);
  }

  &&& tbody tr:not(.case) td:first-child {
    border-left: 1px solid rgba(34, 36, 38, 0.1);
  }
`

const IndividualRow = (
  { caseId, individual, isProband, numIndividuals }:
  { caseId: string, individual: VlmIndividual, isProband: boolean, numIndividuals: number },
) => {
  const { allelicState, interpretationStatus } = getVariant(individual)
  return (
    <Table.Row className={isProband ? 'case' : undefined}>
      {isProband && <Table.Cell className="ignored" rowSpan={numIndividuals} content={caseId} />}
      <Table.Cell className="ignored">
        {isProband ? <b>{individual.id}</b> : individual.id}
        {isProband && ' (proband)'}
      </Table.Cell>
      <Table.Cell content={formatStatus(individual.sex)} />
      <Table.Cell content={formatStatus(individual.affectedStatus)} />
      <Table.Cell content={allelicState?.label} />
      <Table.Cell collapsing><StatusLabel status={interpretationStatus} /></Table.Cell>
      <Table.Cell collapsing><StatusLabel status={individual.progressStatus} /></Table.Cell>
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
    <CasesTable celled compact>
      <Table.Header fullWidth>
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
    </CasesTable>
  ) : <Message info content="No match details returned" />
)

export default React.memo(VlmMatchDetails)
