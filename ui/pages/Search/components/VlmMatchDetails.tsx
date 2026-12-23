/* eslint-disable react/no-array-index-key */

import React from 'react'
import styled from 'styled-components'
import { Icon, Label, List, Message, Popup, SemanticCOLORS, Table } from 'semantic-ui-react'

import { HorizontalSpacer } from '../../../shared/components/Spacers'
import { compareObjects } from '../../../shared/utils/sortUtils'
import { snakecaseToTitlecase } from '../../../shared/utils/stringUtils'

type OntologyClass = {
  id?: string
  label: string
}

type VlmPhenotype = OntologyClass & {
  excluded?: boolean
}

type VlmResource = {
  name: string | null
  version: string | null
  namespacePrefix: string | null
  iriPrefix: string | null
}

type VlmVariant = {
  interpretationStatus?: string | null
  allelicState?: OntologyClass | null
}

type VlmInterpretation = {
  progressStatus: string | null
  disease: OntologyClass | null
  variants: VlmVariant[]
}

type VlmIndividual = {
  id: string
  sex: string | null
  affectedStatus: string | null
  paternalId: string | null
  maternalId: string | null
  phenotypes: VlmPhenotype[]
  interpretations: VlmInterpretation[]
  contactEmail: string | null
  resources: VlmResource[]
}

type VlmCase = {
  id: string
  proband: VlmIndividual
  relatives: VlmIndividual[]
  resources: VlmResource[]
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

const TermLink = ({ id, resources, content }: { id?: string, resources: VlmResource[], content: string }) => {
  const [prefix, code] = (id || '').split(':')
  const resource = resources.find(({ namespacePrefix }) => namespacePrefix?.toLowerCase() === prefix.toLowerCase())
  if (!resource) {
    return <span>{content}</span>
  }
  const { name, version, iriPrefix } = resource
  const title = [id, name, version && `version ${version}`].filter(val => val).join(', ')
  // the prefix comes from another node, so only ever link to a web address
  return code && /^https?:\/\//.test(iriPrefix || '') ? (
    <a href={`${iriPrefix}${code}`} title={title} target="_blank" rel="noreferrer">{content}</a>
  ) : <span title={title}>{content}</span>
}

const OntologyTerm = ({ term, resources }: { term: OntologyClass, resources: VlmResource[] }) => (
  <span>
    {term.label}
    {term.id && ' ('}
    {term.id && <TermLink id={term.id} resources={resources} content={term.id} />}
    {term.id && ')'}
  </span>
)

const getDiseases = ({ interpretations }: VlmIndividual): OntologyClass[] => interpretations.reduce(
  (acc, { disease }) => (disease ? [...acc, disease] : acc), [] as OntologyClass[],
)

const getVariants = ({ interpretations }: VlmIndividual): VlmVariant[] => interpretations.reduce(
  (acc, { variants }) => [...acc, ...variants], [] as VlmVariant[],
)

// nodes can list variants other than the searched one
const getVariant = (individual: VlmIndividual): VlmVariant => {
  const variants = getVariants(individual)
  return variants.length === 1 ? variants[0] : {}
}

const formatCaseStatuses = ({ interpretations }: VlmIndividual): string => interpretations.map(
  ({ progressStatus }) => formatStatus(progressStatus),
).join(', ')

const formatDiseases = (individual: VlmIndividual): string => getDiseases(individual).map(
  formatOntologyClass,
).join(', ')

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
  { content: 'Case Status', getSortValue: formatCaseStatuses },
  { content: 'Disease', getSortValue: formatDiseases },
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

// pedigrees use 0 for an unknown parent
const formatParentId = (parentId: string | null): string => (parentId && parentId !== '0' ? parentId : '')

const getInterpretationInfo = ({ interpretations }: VlmIndividual): string[][] => interpretations.reduce(
  (acc, { progressStatus, disease, variants }) => [
    ...acc,
    ['Interpretation', [formatStatus(progressStatus), formatOntologyClass(disease)].filter(val => val).join(', ')],
    ...variants.map(({ allelicState, interpretationStatus }) => [
      'Variant', [allelicState?.label, formatStatus(interpretationStatus)].filter(val => val).join(', '),
    ]),
  ], [] as string[][],
)

const getIndividualInfo = (individual: VlmIndividual): string[][] => [
  ['Paternal ID', formatParentId(individual.paternalId)],
  ['Maternal ID', formatParentId(individual.maternalId)],
  ...(individual.interpretations.length > 1 || getVariants(individual).length > 1 ?
    getInterpretationInfo(individual) : []),
].filter(([, value]) => value)

const IndividualInfo = ({ info }: { info: string[][] }) => (
  <Popup
    trigger={<Icon name="info circle" color="grey" />}
    position="right center"
    wide="very"
    hoverable
    content={(
      <List>
        {info.map(([label, value], i) => (
          <List.Item key={i}>
            <b>{`${label}: `}</b>
            {value}
          </List.Item>
        ))}
      </List>
    )}
  />
)

const IndividualRow = (
  { vlmCase, individual, isProband }: { vlmCase: VlmCase, individual: VlmIndividual, isProband: boolean },
) => {
  const { allelicState, interpretationStatus } = getVariant(individual)
  // eslint-disable-next-line react-perf/jsx-no-new-array-as-prop
  const resources = [...individual.resources, ...vlmCase.resources]
  const info = getIndividualInfo(individual)
  return (
    <Table.Row className={isProband ? 'case' : undefined}>
      {isProband && <Table.Cell className="ignored" rowSpan={vlmCase.relatives.length + 1} content={vlmCase.id} />}
      <Table.Cell className="ignored">
        {isProband ? <b>{individual.id}</b> : individual.id}
        {isProband && ' (proband)'}
        {info.length > 0 && <HorizontalSpacer width={5} />}
        {info.length > 0 && <IndividualInfo info={info} />}
      </Table.Cell>
      <Table.Cell content={formatStatus(individual.sex)} />
      <Table.Cell content={formatStatus(individual.affectedStatus)} />
      <Table.Cell>
        {allelicState && <TermLink id={allelicState.id} resources={resources} content={allelicState.label} />}
      </Table.Cell>
      <Table.Cell collapsing><StatusLabel status={interpretationStatus} /></Table.Cell>
      <Table.Cell collapsing>
        {individual.interpretations.map(({ progressStatus }, i) => <StatusLabel key={i} status={progressStatus} />)}
      </Table.Cell>
      <Table.Cell>
        {getDiseases(individual).map((disease, i) => (
          <span key={i}>
            {i > 0 && ', '}
            <OntologyTerm term={disease} resources={resources} />
          </span>
        ))}
      </Table.Cell>
      <Table.Cell>
        {individual.phenotypes.map((phenotype, i) => (
          <span key={i}>
            {i > 0 && ', '}
            <OntologyTerm term={phenotype} resources={resources} />
            {phenotype.excluded && ' (excluded)'}
          </span>
        ))}
      </Table.Cell>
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

  state: VlmMatchDetailsState = { column: null, direction: ASCENDING }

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
          {this.getSortedCases().map((vlmCase, caseIndex) => [vlmCase.proband, ...vlmCase.relatives].map(
            (individual, i) => (
              <IndividualRow
                key={`${caseIndex}-${i}`}
                vlmCase={vlmCase}
                individual={individual}
                isProband={i === 0}
              />
            ),
          ))}
        </Table.Body>
      </CasesTable>
    )
  }

}

export default VlmMatchDetails
