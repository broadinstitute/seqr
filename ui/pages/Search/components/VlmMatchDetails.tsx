import React from 'react'
import styled from 'styled-components'
import { Label, Message, SemanticCOLORS, Table } from 'semantic-ui-react'

import { compareObjects } from '../../../shared/utils/sortUtils'
import { snakecaseToTitlecase } from '../../../shared/utils/stringUtils'

type OntologyClass = {
  id?: string
  label: string
}

type VlmPhenotype = OntologyClass & {
  excluded?: boolean
}

type VlmVariant = {
  interpretationStatus?: string
  allelicState?: OntologyClass | null
}

type VlmIndividual = {
  id: string
  sex: string | null
  affectedStatus: string | null
  phenotypes: VlmPhenotype[]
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

const formatPhenotypes = ({ phenotypes }: VlmIndividual): string => phenotypes.map(
  phenotype => `${formatOntologyClass(phenotype)}${phenotype.excluded ? ' (excluded)' : ''}`,
).join(', ')

type Column = {
  content: string
  getSortValue: (proband: VlmIndividual, caseId: string) => string | null | undefined
}

const COLUMNS: Column[] = [
  { content: 'Case', getSortValue: (proband, caseId) => caseId },
  { content: 'Individual', getSortValue: ({ id }) => id },
  { content: 'Sex', getSortValue: ({ sex }) => sex },
  { content: 'Affected', getSortValue: ({ affectedStatus }) => affectedStatus },
  { content: 'Zygosity', getSortValue: proband => getVariant(proband).allelicState?.label },
  { content: 'Variant Status', getSortValue: proband => getVariant(proband).interpretationStatus },
  { content: 'Case Status', getSortValue: ({ progressStatus }) => progressStatus },
  { content: 'Disease', getSortValue: ({ disease }) => formatOntologyClass(disease) },
  { content: 'Phenotypes', getSortValue: formatPhenotypes },
  { content: 'Contact', getSortValue: ({ contactEmail }) => contactEmail },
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
      <Table.Cell content={formatPhenotypes(individual)} />
      <Table.Cell>
        {individual.contactEmail && <a href={`mailto:${individual.contactEmail}`}>{individual.contactEmail}</a>}
      </Table.Cell>
    </Table.Row>
  )
}

const ASCENDING = 'ascending'
const DESCENDING = 'descending'

type VlmMatchDetailsProps = {
  vlmDetails: VlmCase[]
}

type VlmMatchDetailsState = {
  column: Column | null
  direction: typeof ASCENDING | typeof DESCENDING
}

class VlmMatchDetails extends React.PureComponent<VlmMatchDetailsProps, VlmMatchDetailsState> {

  constructor(props: VlmMatchDetailsProps) {
    super(props)
    this.state = { column: null, direction: ASCENDING }
  }

  handleSort = (clickedColumn: Column) => () => {
    const { column, direction } = this.state
    this.setState({
      column: clickedColumn,
      direction: column === clickedColumn && direction === ASCENDING ? DESCENDING : ASCENDING,
    })
  }

  getSortedCases = (): VlmCase[] => {
    const { vlmDetails } = this.props
    const { column, direction } = this.state
    if (!column) {
      return vlmDetails
    }
    const sortedCases = vlmDetails.map(
      vlmCase => ({ vlmCase, value: column.getSortValue(vlmCase.proband, vlmCase.id) || null }),
    ).sort(compareObjects('value')).map(({ vlmCase }) => vlmCase)
    return direction === DESCENDING ? sortedCases.reverse() : sortedCases
  }

  render() {
    const { vlmDetails } = this.props
    const { column, direction } = this.state
    if (!vlmDetails.length) {
      return <Message info content="No match details returned" />
    }
    return (
      <CasesTable celled compact sortable>
        <Table.Header fullWidth>
          <Table.Row>
            {COLUMNS.map(col => (
              <Table.HeaderCell
                key={col.content}
                content={col.content}
                sorted={column === col ? direction : undefined}
                onClick={this.handleSort(col)}
              />
            ))}
          </Table.Row>
        </Table.Header>
        <Table.Body>
          {this.getSortedCases().map(({ id, proband, relatives }, caseIndex) => [proband, ...relatives].map(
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
    )
  }

}

export default VlmMatchDetails
